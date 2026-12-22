"""Applicant identity verification runs: evidence collection, persistence, history and access.

Each run is stored as an ``IdentityVerification`` row owned by the application (claims keep their
own rows). Runs are versioned and never overwritten. ``input_fingerprint`` covers the verifier
version, the processed documents and the registered identity, so running again with unchanged
inputs returns the existing run instead of creating a duplicate.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import Permission, has_permission
from app.models import Application, IdentityVerification, InsurancePolicy, MedicalAssessment, User
from app.models.enums import ApplicantIdentityOutcome as O
from app.models.enums import DocumentStatus, IdentityStatus, ReviewStatus
from app.repositories.claims import AuditRepository
from app.verification.applicant_identity import VERSION, ApplicantIdentityVerifier, Registration, collect_evidence

# Claims-compatible status kept on every row (the applicant outcome is authoritative).
_STATUS = {O.MATCH: IdentityStatus.VERIFIED, O.PARTIAL_MATCH: IdentityStatus.VERIFIED_WITH_VARIATIONS,
           O.MISMATCH: IdentityStatus.MISMATCH, O.MANUAL_REVIEW_REQUIRED: IdentityStatus.MISMATCH,
           O.UNABLE_TO_VERIFY: IdentityStatus.INSUFFICIENT}
WITHHELD = "withheld"


def _registration(db: Session, application: Application) -> Registration:
    c = application.customer
    address = ", ".join(x for x in (c.address_line, c.city, c.state, c.postal_code) if x) or None
    holder = None
    if application.policy_number:
        holder = db.scalar(select(InsurancePolicy.holder_name).where(InsurancePolicy.policy_number == application.policy_number))
    gender = c.gender.value if c.gender and c.gender.value != "undisclosed" else None
    return Registration(full_name=c.full_name, date_of_birth=c.date_of_birth, gender=gender, address=address,
                        identifiers=c.identifiers or {}, declared_age=application.declared_age, policy_holder=holder,
                        customer_number=c.customer_number, application_reference=application.reference)


def _fingerprint(reg: Registration, doc_hashes: list[str], min_conf: float) -> str:
    payload = json.dumps({"verifier": VERSION, "documents": sorted(doc_hashes), "min_confidence": min_conf,
                          "registration": {"name": reg.full_name, "dob": reg.date_of_birth.isoformat() if reg.date_of_birth else None,
                                           "gender": reg.gender, "address": reg.address, "declared_age": reg.declared_age,
                                           "policy_holder": reg.policy_holder,
                                           "identifiers": {k: v.get("sha256") for k, v in sorted((reg.identifiers or {}).items())}}},
                         sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


class ApplicantIdentityService:
    def __init__(self, db: Session):
        self.db = db
        self.audit = AuditRepository(db)

    def verify(self, application: Application, user: User | None, *, assessment: MedicalAssessment | None = None,
               commit: bool = True) -> tuple[IdentityVerification, bool]:
        """Returns (verification, created). Identical inputs return the existing run (created False)."""
        docs = list(application.documents)
        pending = [d.original_filename for d in docs if d.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING)]
        if pending:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Documents still processing: {', '.join(pending)}")
        processed = [d for d in docs if d.status == DocumentStatus.PROCESSED]
        reg = _registration(self.db, application)
        min_conf = get_settings().extraction_min_confidence
        fp = _fingerprint(reg, [d.sha256 for d in processed], min_conf)
        existing = self.db.scalar(select(IdentityVerification).where(IdentityVerification.application_id == application.id,
                                                                     IdentityVerification.input_fingerprint == fp))
        if existing is not None:
            return existing, False

        evidence = collect_evidence([{
            "id": str(d.id), "filename": d.original_filename, "document_type": d.document_type.value,
            "detected_type": d.detected_type.value if d.detected_type else None, "page_texts": d.page_texts or [],
            "page_meta": d.page_meta or [], "ocr_confidence": d.ocr_confidence} for d in processed])
        r = ApplicantIdentityVerifier(reg, evidence, min_confidence=min_conf).run()
        version = (self.db.scalar(select(func.max(IdentityVerification.version))
                                  .where(IdentityVerification.application_id == application.id)) or 0) + 1
        iv = IdentityVerification(
            application_id=application.id, assessment_id=assessment.id if assessment else None, version=version,
            status=_STATUS[r.outcome], outcome=r.outcome, reason=r.reason, summary=r.summary, reference=r.reference,
            name_comparisons=r.rows["name"], dob_comparisons=r.rows["date_of_birth"], document_numbers=r.rows["id_number"],
            missing=r.missing, field_results=r.fields, discrepancies=r.discrepancies, input_fingerprint=fp,
            review_status=ReviewStatus.NOT_REQUIRED if r.outcome == O.MATCH else ReviewStatus.PENDING,
            triggered_by_id=user.id if user else None)
        self.db.add(iv)
        self.db.flush()
        # Outcome and counts only: names, dates and numbers are not copied into the audit log.
        self.audit.log("application", application.id, "applicant_identity_verified", user, identity_verification_id=iv.id,
                       version=version, outcome=r.outcome, discrepancies=len(r.discrepancies),
                       missing_required=sum(1 for m in r.missing if m["required"]),
                       assessment_id=assessment.id if assessment else None)
        if commit:
            self.db.commit()
        return iv, True

    def history(self, application: Application) -> list[IdentityVerification]:
        return list(self.db.scalars(select(IdentityVerification).where(IdentityVerification.application_id == application.id)
                                    .order_by(IdentityVerification.version.desc())))

    def latest(self, application: Application) -> IdentityVerification | None:
        return self.db.scalar(select(IdentityVerification).where(IdentityVerification.application_id == application.id)
                              .order_by(IdentityVerification.version.desc()).limit(1))

    def get_or_404(self, application: Application, verification_id: uuid.UUID) -> IdentityVerification:
        iv = self.db.get(IdentityVerification, verification_id)
        if iv is None or iv.application_id != application.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Identity verification not found")
        return iv


# ---------------------------------------------------------------- output masking
def _strip_numbers(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out = []
    for r in rows or []:
        if r.get("label") in ("aadhaar_number", "pan_number", "driving_license_number", "passport_number", "voter_id_number"):
            r = {**r, "value": WITHHELD if r.get("value") else None, "raw": None}
        out.append(r)
    return out


def visible(iv: IdentityVerification, user: User) -> dict[str, Any]:
    """Identity numbers are stored masked only; without biometric:view even the masked values are withheld."""
    data = {k: getattr(iv, k) for k in ("id", "application_id", "assessment_id", "version", "outcome", "status", "reason",
                                        "summary", "reference", "name_comparisons", "dob_comparisons", "document_numbers",
                                        "missing", "field_results", "discrepancies", "review_status", "created_at")}
    if has_permission(user, Permission.BIOMETRIC_VIEW):
        return data
    data["reference"] = {**(iv.reference or {}), "identifiers": {k: WITHHELD for k in (iv.reference or {}).get("identifiers", {})}}
    data["document_numbers"] = _strip_numbers(iv.document_numbers)
    data["discrepancies"] = _strip_numbers(iv.discrepancies)
    fields = []
    for f in iv.field_results or []:
        if f.get("field") == "id_number":
            f = {**f, "registration": WITHHELD if f.get("registration") else None,
                 "sources": {s: _strip_numbers(rows) for s, rows in (f.get("sources") or {}).items()}}
        fields.append(f)
    data["field_results"] = fields
    return data
