"""Identity and photo verification services, plus biometric retention/erasure.

Biometric handling rules implemented here:
* Photo verification requires an active, purpose-specific consent from the customer.
* Only face crops (aligned 112x112 JPEGs) are kept, under ``biometric/`` in storage, until
  ``purge_after`` (BIOMETRIC_RETENTION_DAYS). Embeddings are never stored.
* Crops and customer photographs are served only to users with BIOMETRIC_VIEW; every access
  is written to the audit log.
* Consent withdrawal or ``purge_expired`` erases crops and customer photographs.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import Permission, has_permission
from app.models import Claim, ClaimDocument, Customer, IdentityVerification, PhotoVerification, User
from app.models.enums import FINAL_STATUSES, PHOTO_ID_DOCUMENT_TYPES, DocumentStatus, DocumentType, ReviewStatus
from app.repositories.claims import AuditRepository
from app.schemas.customer import PhotoReview, PhotoVerificationOut, PhotoVerificationRequest
from app.services.storage import get_storage
from app.verification.identity import IdentityVerifier
from app.verification.photo import verify_photo

log = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt


# ============================================================================ identity
def run_identity_verification(db: Session, claim: Claim, user: User) -> IdentityVerification:
    from app.services.claims import ClaimService

    pending = [d.original_filename for d in claim.documents if d.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING)]
    if pending:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Documents still processing: {', '.join(pending)}")
    _, _, docs = ClaimService(db).snapshot(claim)
    cust = claim.customer
    reference = ({"full_name": cust.full_name, "date_of_birth": cust.date_of_birth.isoformat() if cust.date_of_birth else None,
                  "source": f"customer record {cust.customer_number}"} if cust else
                 {"full_name": claim.claimant_name, "date_of_birth": None, "source": f"claim {claim.claim_number}"})
    result = IdentityVerifier(
        category=claim.category.value, reference=reference, documents=docs,
        policy_holder=claim.policy.holder_name if claim.policy else None,
        known_identifiers=(cust.identifiers if cust else None),
        min_confidence=get_settings().extraction_min_confidence,
    ).run()
    version = (db.scalar(select(func.max(IdentityVerification.version)).where(IdentityVerification.claim_id == claim.id)) or 0) + 1
    iv = IdentityVerification(claim_id=claim.id, version=version, triggered_by_id=user.id, **{
        k: v for k, v in result.to_dict().items()})
    db.add(iv)
    db.flush()
    AuditRepository(db).log("claim", claim.id, "identity_verification_completed", user, identity_verification_id=iv.id,
                            version=version, status=iv.status)
    db.commit()
    return iv


def latest_identity(db: Session, claim_id: uuid.UUID) -> IdentityVerification | None:
    return db.scalar(select(IdentityVerification).where(IdentityVerification.claim_id == claim_id)
                     .order_by(IdentityVerification.version.desc()).limit(1))


# ============================================================================ photo
def _pick(claim: Claim, doc_id: uuid.UUID | None, types: list[DocumentType], label: str) -> ClaimDocument:
    if doc_id:
        doc = next((d for d in claim.documents if d.id == doc_id), None)
        if doc is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{label} document not found on this claim")
        return doc
    for t in types:
        for d in claim.documents:
            if (d.document_type == t or d.detected_type == t) and d.status == DocumentStatus.PROCESSED:
                return d
    raise HTTPException(status.HTTP_409_CONFLICT, f"No processed {label} document on this claim")


def run_photo_verification(db: Session, claim: Claim, req: PhotoVerificationRequest, user: User) -> PhotoVerification:
    from app.services.customers import active_biometric_consent

    if claim.status in FINAL_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, "Claim is already decided")
    if claim.customer is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Link the claim to a customer record before photo verification "
                                                      "(consent is recorded per customer)")
    consent = active_biometric_consent(claim.customer)
    if consent is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The customer has not given (or has withdrawn) consent for "
                                                       "biometric photo verification")
    ref_doc = _pick(claim, req.reference_document_id, PHOTO_ID_DOCUMENT_TYPES, "photo identity")
    photo_doc = _pick(claim, req.photo_document_id, [DocumentType.CUSTOMER_PHOTO], "customer photograph")
    if ref_doc.id == photo_doc.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Reference and photograph must be different documents")

    storage = get_storage()
    res = verify_photo((storage.load(ref_doc.storage_key), ref_doc.content_type),
                       (storage.load(photo_doc.storage_key), photo_doc.content_type))
    s = get_settings()
    pv = PhotoVerification(
        id=uuid.uuid4(), claim_id=claim.id, reference_document_id=ref_doc.id, photo_document_id=photo_doc.id,
        consent_id=consent.id, provider=res.provider, provider_model=res.provider_model, outcome=res.outcome,
        similarity=res.similarity, threshold=res.threshold, inconclusive_margin=res.margin,
        reference_face=res.reference.public(), photo_face=res.photo.public(), limitations=res.limitations,
        review_status=ReviewStatus.PENDING if res.review_required else ReviewStatus.NOT_REQUIRED,
        purge_after=_utcnow() + timedelta(days=s.biometric_retention_days), triggered_by_id=user.id,
    )
    for attr, crop, name in (("reference_crop_key", res.reference_crop, "reference"), ("photo_crop_key", res.photo_crop, "photo")):
        if crop:
            key = f"biometric/{claim.id}/{pv.id}/{name}.jpg"
            storage.save(key, crop, "image/jpeg")
            setattr(pv, attr, key)
    db.add(pv)
    db.flush()
    AuditRepository(db).log("claim", claim.id, "photo_verification_completed", user, photo_verification_id=pv.id,
                            outcome=pv.outcome, similarity=pv.similarity, threshold=pv.threshold,
                            review_status=pv.review_status, provider=pv.provider, consent_id=consent.id)
    db.commit()
    return pv


def review_photo(db: Session, pv: PhotoVerification, data: PhotoReview, user: User) -> PhotoVerification:
    if not has_permission(user, Permission.BIOMETRIC_REVIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: biometric:review")
    if pv.triggered_by_id == user.id and not has_permission(user, Permission.USER_MANAGE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Four-eyes rule: review must be done by a different user")
    pv.review_status, pv.review_note = data.decision, data.note
    pv.reviewed_by_id, pv.reviewed_at = user.id, _utcnow()
    AuditRepository(db).log("claim", pv.claim_id, "photo_verification_reviewed", user, photo_verification_id=pv.id,
                            decision=data.decision, note=data.note)
    db.commit()
    return pv


def photo_out(pv: PhotoVerification, user: User) -> PhotoVerificationOut:
    out = PhotoVerificationOut.model_validate(pv)
    retained = pv.purged_at is None and bool(pv.reference_crop_key or pv.photo_crop_key)
    return out.model_copy(update={"images_available": retained and has_permission(user, Permission.BIOMETRIC_VIEW)})


def load_crop(db: Session, pv: PhotoVerification, which: str, user: User) -> bytes:
    if not has_permission(user, Permission.BIOMETRIC_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: biometric:view")
    key = pv.reference_crop_key if which == "reference" else pv.photo_crop_key if which == "photo" else None
    if pv.purged_at or not key:
        raise HTTPException(status.HTTP_410_GONE, "Face image has been erased under the retention policy")
    AuditRepository(db).log("claim", pv.claim_id, "biometric_image_viewed", user, photo_verification_id=pv.id, image=which)
    db.commit()
    return get_storage().load(key)


# ============================================================================ erasure & retention
def _erase_verification(pv: PhotoVerification) -> None:
    storage = get_storage()
    for key in (pv.reference_crop_key, pv.photo_crop_key):
        if key:
            storage.delete(key)
    pv.reference_crop_key = pv.photo_crop_key = None
    pv.purged_at = _utcnow()


def _erase_customer_photos(db: Session, claim: Claim) -> int:
    n = 0
    for d in list(claim.documents):
        if d.document_type == DocumentType.CUSTOMER_PHOTO or d.detected_type == DocumentType.CUSTOMER_PHOTO:
            get_storage().delete(d.storage_key)
            db.delete(d)
            n += 1
    return n


def erase_customer_biometrics(db: Session, customer: Customer, user: User | None, reason: str) -> dict:
    erased = {"face_images": 0, "customer_photos": 0}
    for claim in customer.claims:
        for pv in db.scalars(select(PhotoVerification).where(PhotoVerification.claim_id == claim.id,
                                                             PhotoVerification.purged_at.is_(None))):
            erased["face_images"] += bool(pv.reference_crop_key) + bool(pv.photo_crop_key)
            _erase_verification(pv)
        erased["customer_photos"] += _erase_customer_photos(db, claim)
    AuditRepository(db).log("customer", customer.id, "biometric_data_erased", user, reason=reason, **erased)
    return erased


def purge_expired(db: Session) -> dict:
    """Erase face crops and customer photographs whose retention period has passed.
    Run daily (cron / scheduled job): ``python -m app.services.biometrics``."""
    now = _utcnow()
    count = {"verifications": 0, "customer_photos": 0}
    claims: set[uuid.UUID] = set()
    for pv in db.scalars(select(PhotoVerification).where(PhotoVerification.purged_at.is_(None))):
        if _aware(pv.purge_after) and _aware(pv.purge_after) <= now:
            _erase_verification(pv)
            count["verifications"] += 1
            claims.add(pv.claim_id)
    for cid in claims:
        if claim := db.get(Claim, cid):
            count["customer_photos"] += _erase_customer_photos(db, claim)
    AuditRepository(db).log("system", "biometric-retention", "biometric_retention_purge", None, **count)
    db.commit()
    return count


if __name__ == "__main__":
    from app.database.session import SessionLocal

    with SessionLocal() as _db:
        print(purge_expired(_db))
