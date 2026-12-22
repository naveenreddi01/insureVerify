"""Customer management and consent records."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.models import Claim, Consent, Customer, InsurancePolicy, User
from app.models.enums import ConsentPurpose
from app.repositories.claims import AuditRepository
from app.schemas.customer import ConsentCreate, CustomerCreate, CustomerDetail, CustomerListItem, CustomerUpdate
from app.verification.id_numbers import digits, fingerprint, validate_aadhaar, validate_pan


def _identifier_entry(kind: str, raw: str, name: str) -> dict:
    if kind == "aadhaar_number":
        res = validate_aadhaar(raw)
        fp = fingerprint("aadhaar", digits(raw))
    else:
        res = validate_pan(raw, name)
        fp = fingerprint(kind, raw)
    if res.valid is False:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"{kind.replace('_', ' ')} is not well-formed: " +
                            "; ".join(c["detail"] for c in res.checks if c["passed"] is False))
    return {"masked": res.value_masked, "sha256": fp, "format_valid": res.valid, "verification_level": "format_only"}


class CustomerService:
    def __init__(self, db: Session):
        self.db = db
        self.audit = AuditRepository(db)

    def get_or_404(self, customer_id: uuid.UUID) -> Customer:
        c = self.db.scalar(select(Customer).where(Customer.id == customer_id).options(
            selectinload(Customer.consents), selectinload(Customer.policies), selectinload(Customer.claims)))
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
        return c

    def _next_number(self) -> str:
        prefix = f"CUS-{date.today().year}-"
        last = self.db.scalar(select(func.max(Customer.customer_number)).where(Customer.customer_number.like(f"{prefix}%")))
        return f"{prefix}{(int(last.rsplit('-', 1)[1]) + 1) if last else 1:06d}"

    def search(self, q: str | None, page: int, page_size: int) -> tuple[list[CustomerListItem], int]:
        stmt = select(Customer)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Customer.full_name.ilike(like), Customer.customer_number.ilike(like),
                                  Customer.email.ilike(like), Customer.phone.ilike(like)))
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(stmt.order_by(Customer.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
                               .options(selectinload(Customer.consents))).all()
        ids = [c.id for c in rows]
        pc = dict(self.db.execute(select(InsurancePolicy.customer_id, func.count()).where(InsurancePolicy.customer_id.in_(ids))
                                  .group_by(InsurancePolicy.customer_id)).all()) if ids else {}
        cc = dict(self.db.execute(select(Claim.customer_id, func.count()).where(Claim.customer_id.in_(ids))
                                  .group_by(Claim.customer_id)).all()) if ids else {}
        return [CustomerListItem.model_validate(c).model_copy(update={
            "policy_count": pc.get(c.id, 0), "claim_count": cc.get(c.id, 0),
            "biometric_consent": active_biometric_consent(c) is not None}) for c in rows], total

    def create(self, data: CustomerCreate, user: User) -> Customer:
        identifiers = {}
        for kind in ("aadhaar_number", "pan_number"):
            if raw := getattr(data, kind):
                identifiers[kind] = _identifier_entry(kind, raw, data.full_name)
        c = Customer(customer_number=self._next_number(), identifiers=identifiers, created_by_id=user.id,
                     **data.model_dump(exclude={"aadhaar_number", "pan_number", "biometric_consent", "consent_method"}))
        self.db.add(c)
        self.db.flush()
        self.audit.log("customer", c.id, "customer_created", user, customer_number=c.customer_number,
                       identifiers=sorted(identifiers))
        if data.biometric_consent:
            self._add_consent(c, ConsentCreate(customer_informed=True, method=data.consent_method), user)
        self.db.commit()
        return c

    def update(self, c: Customer, data: CustomerUpdate, user: User) -> Customer:
        changes = []
        payload = data.model_dump(exclude_unset=True)
        for kind in ("aadhaar_number", "pan_number"):
            if raw := payload.pop(kind, None):
                c.identifiers = {**(c.identifiers or {}), kind: _identifier_entry(kind, raw, payload.get("full_name") or c.full_name)}
                changes.append(kind)
        for k, v in payload.items():
            if getattr(c, k) != v:
                setattr(c, k, v)
                changes.append(k)
        if changes:
            self.audit.log("customer", c.id, "customer_updated", user, fields=changes)  # values not logged (PII)
        self.db.commit()
        return c

    def _add_consent(self, c: Customer, data: ConsentCreate, user: User) -> Consent:
        consent = Consent(customer_id=c.id, purpose=data.purpose, method=data.method,
                          notice_version=get_settings().biometric_consent_notice_version, captured_by_id=user.id)
        self.db.add(consent)
        self.db.flush()
        self.audit.log("customer", c.id, "consent_granted", user, consent_id=consent.id, purpose=data.purpose,
                       notice_version=consent.notice_version, method=data.method)
        return consent

    def grant_consent(self, c: Customer, data: ConsentCreate, user: User) -> Consent:
        if any(x.active and x.purpose == data.purpose for x in c.consents):
            raise HTTPException(status.HTTP_409_CONFLICT, "An active consent for this purpose already exists")
        consent = self._add_consent(c, data, user)
        self.db.commit()
        return consent

    def withdraw_consent(self, c: Customer, consent_id: uuid.UUID, user: User) -> Consent:
        consent = next((x for x in c.consents if x.id == consent_id), None)
        if consent is None or not consent.active:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Active consent not found")
        consent.withdrawn_at = datetime.now(timezone.utc)
        self.audit.log("customer", c.id, "consent_withdrawn", user, consent_id=consent.id, purpose=consent.purpose)
        if consent.purpose == ConsentPurpose.BIOMETRIC_PHOTO_VERIFICATION:
            from app.services.biometrics import erase_customer_biometrics

            erase_customer_biometrics(self.db, c, user, reason="consent_withdrawn")
        self.db.commit()
        return consent

    def to_detail(self, c: Customer) -> CustomerDetail:
        return CustomerDetail.model_validate(c).model_copy(update={
            "policy_count": len(c.policies), "claim_count": len(c.claims),
            "biometric_consent": active_biometric_consent(c) is not None,
            "identifiers": {k: {"masked": v.get("masked"), "format_valid": v.get("format_valid"),
                                "verification_level": v.get("verification_level")} for k, v in (c.identifiers or {}).items()},
        })


def active_biometric_consent(c: Customer) -> Consent | None:
    return next((x for x in c.consents if x.active and x.purpose == ConsentPurpose.BIOMETRIC_PHOTO_VERIFICATION), None)
