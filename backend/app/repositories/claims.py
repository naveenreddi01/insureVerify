from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Assessment, AuditLog, Claim, ClaimDocument, InsurancePolicy
from app.models.enums import ClaimStatus, InsuranceCategory, Recommendation


class ClaimRepository:
    def __init__(self, db: Session):
        self.db = db

    def get(self, claim_id: uuid.UUID, *, full: bool = False) -> Claim | None:
        stmt = select(Claim).where(Claim.id == claim_id)
        if full:
            stmt = stmt.options(
                selectinload(Claim.documents),
                selectinload(Claim.policy),
                selectinload(Claim.customer),
                selectinload(Claim.assessments).selectinload(Assessment.findings),
                selectinload(Claim.decisions),
            )
        return self.db.scalar(stmt)

    def search(self, *, q: str | None, category: InsuranceCategory | None, status: ClaimStatus | None,
               recommendation: Recommendation | None, date_from: date | None, date_to: date | None,
               sort: str, page: int, page_size: int) -> tuple[list[tuple[Claim, int]], int]:
        doc_count = (select(ClaimDocument.claim_id, func.count().label("n")).group_by(ClaimDocument.claim_id).subquery())
        stmt: Select = select(Claim, func.coalesce(doc_count.c.n, 0)).outerjoin(doc_count, doc_count.c.claim_id == Claim.id)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Claim.claim_number.ilike(like), Claim.claimant_name.ilike(like),
                                  Claim.policy_number.ilike(like), Claim.description.ilike(like)))
        if category:
            stmt = stmt.where(Claim.category == category)
        if status:
            stmt = stmt.where(Claim.status == status)
        if recommendation:
            stmt = stmt.where(Claim.latest_recommendation == recommendation)
        if date_from:
            stmt = stmt.where(Claim.incident_date >= date_from)
        if date_to:
            stmt = stmt.where(Claim.incident_date <= date_to)

        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        order = {
            "-created_at": Claim.created_at.desc(), "created_at": Claim.created_at.asc(),
            "-claim_amount": Claim.claim_amount.desc(), "claim_amount": Claim.claim_amount.asc(),
            "-risk_score": Claim.risk_score.desc().nulls_last(), "incident_date": Claim.incident_date.asc(),
            "-incident_date": Claim.incident_date.desc(),
        }.get(sort, Claim.created_at.desc())
        rows = self.db.execute(stmt.order_by(order).offset((page - 1) * page_size).limit(page_size)).all()
        return [(r[0], int(r[1])) for r in rows], total

    def next_claim_number(self) -> str:
        year = date.today().year
        prefix = f"CLM-{year}-"
        last = self.db.scalar(select(func.max(Claim.claim_number)).where(Claim.claim_number.like(f"{prefix}%")))
        n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{n:06d}"

    def policy_by_number(self, number: str) -> InsurancePolicy | None:
        return self.db.scalar(select(InsurancePolicy).where(func.upper(InsurancePolicy.policy_number) == number.strip().upper()))

    def claims_on_policy_since(self, policy_number: str, since: date, exclude: uuid.UUID) -> int:
        return self.db.scalar(select(func.count()).select_from(Claim).where(
            Claim.policy_number == policy_number, Claim.incident_date >= since, Claim.id != exclude)) or 0

    def duplicate_documents(self, claim: Claim) -> list[dict]:
        hashes = {d.sha256: d for d in claim.documents}
        if not hashes:
            return []
        rows = self.db.execute(
            select(ClaimDocument.sha256, Claim.claim_number).join(Claim, Claim.id == ClaimDocument.claim_id)
            .where(ClaimDocument.sha256.in_(hashes), ClaimDocument.claim_id != claim.id)
        ).all()
        return [{"document_id": str(hashes[h].id), "filename": hashes[h].original_filename, "other_claim_number": num}
                for h, num in rows]

    def history(self, claim: Claim) -> dict:
        return {
            "claims_on_policy_last_12m": self.claims_on_policy_since(claim.policy_number, claim.incident_date - timedelta(days=365), claim.id),
            "duplicate_documents": self.duplicate_documents(claim),
        }


class AuditRepository:
    def __init__(self, db: Session):
        self.db = db

    def log(self, entity_type: str, entity_id: uuid.UUID | str, action: str, actor=None, **data) -> None:
        self.db.add(AuditLog(entity_type=entity_type, entity_id=str(entity_id), action=action,
                             actor_id=getattr(actor, "id", None), actor_name=getattr(actor, "display_name", "system"),
                             data=_jsonable(data)))

    def for_entity(self, entity_id: str, limit: int = 200) -> list[AuditLog]:
        return list(self.db.scalars(select(AuditLog).where(AuditLog.entity_id == entity_id)
                                    .order_by(AuditLog.created_at.desc()).limit(limit)))

    def recent(self, limit: int = 50) -> list[AuditLog]:
        return list(self.db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)))


def _jsonable(v):
    from datetime import date as _date
    from decimal import Decimal
    from enum import Enum

    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, (Decimal, uuid.UUID, _date)):
        return str(v)
    return v
