from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.knowledge import index_policy
from app.agents.llm import llm_identity
from app.core.config import Settings, get_settings
from app.core.security import ROLE_PERMISSIONS, Permission, get_current_user, require
from app.database.session import get_db
from app.models import Customer, InsurancePolicy, User
from app.models.enums import DocumentType, InsuranceCategory
from app.policy_engine.requirements import CONDITIONAL_DOCUMENTS, REQUIRED_DOCUMENTS
from app.repositories.claims import AuditRepository
from app.schemas.claim import AuditLogOut, PolicyCreate, PolicyOut, UserOut
from app.schemas.dashboard import DashboardOut
from app.services.dashboard import build_dashboard

router = APIRouter()


@router.get("/me", tags=["auth"])
def me(user: User = Depends(get_current_user)):
    return {**UserOut.model_validate(user).model_dump(mode="json"),
            "permissions": sorted(p.value for p in ROLE_PERMISSIONS.get(user.role, set()))}


@router.get("/dev/users", response_model=list[UserOut], tags=["auth"])
def dev_users(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Lists seeded users for the dev role switcher. Disabled outside dev auth mode."""
    if settings.auth_mode != "dev" or settings.environment == "production":
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return list(db.scalars(select(User).where(User.is_active).order_by(User.role)))


@router.get("/dashboard", response_model=DashboardOut, tags=["dashboard"])
def dashboard(db: Session = Depends(get_db), _: User = Depends(require(Permission.CLAIM_READ))):
    return build_dashboard(db)


@router.get("/policies", response_model=list[PolicyOut], tags=["policies"])
def list_policies(q: str | None = Query(default=None, max_length=64), category: InsuranceCategory | None = None,
                  customer_id: uuid.UUID | None = None, limit: int = Query(default=50, le=200),
                  db: Session = Depends(get_db), _: User = Depends(require(Permission.CLAIM_READ))):
    stmt = select(InsurancePolicy).order_by(InsurancePolicy.created_at.desc()).limit(limit)
    if customer_id:
        stmt = stmt.where(InsurancePolicy.customer_id == customer_id)
    if q:
        stmt = stmt.where(InsurancePolicy.policy_number.ilike(f"%{q}%") | InsurancePolicy.holder_name.ilike(f"%{q}%"))
    if category:
        stmt = stmt.where(InsurancePolicy.category == category)
    return list(db.scalars(stmt))


@router.post("/policies", response_model=PolicyOut, status_code=201, tags=["policies"])
def create_policy(data: PolicyCreate, db: Session = Depends(get_db), user: User = Depends(require(Permission.POLICY_MANAGE))):
    if data.end_date <= data.start_date:
        raise HTTPException(422, "end_date must be after start_date")
    if db.scalar(select(InsurancePolicy).where(InsurancePolicy.policy_number == data.policy_number.strip().upper())):
        raise HTTPException(409, "A policy with this number already exists")
    if data.customer_id and db.get(Customer, data.customer_id) is None:
        raise HTTPException(422, "Customer not found")
    policy = InsurancePolicy(**data.model_dump())
    policy.policy_number = policy.policy_number.strip().upper()
    db.add(policy)
    db.flush()
    AuditRepository(db).log("policy", policy.id, "policy_created", user, policy_number=policy.policy_number)
    db.commit()
    index_policy(data.model_dump(mode="json"))
    return policy


@router.get("/audit", response_model=list[AuditLogOut], tags=["audit"])
def audit(limit: int = Query(default=100, le=500), db: Session = Depends(get_db),
          _: User = Depends(require(Permission.AUDIT_READ))):
    return AuditRepository(db).recent(limit)


@router.get("/meta", tags=["meta"])
def meta(_: User = Depends(get_current_user)):
    provider, model = llm_identity()
    from app.core.config import get_settings
    from app.verification.photo import get_face_provider

    fp = get_face_provider()
    return {
        "face_provider": {"name": fp.name if fp else None, "model": fp.model if fp else None,
                          "can_compare": bool(fp and fp.can_compare),
                          "threshold": get_settings().face_match_threshold,
                          "inconclusive_margin": get_settings().face_inconclusive_margin,
                          "retention_days": get_settings().biometric_retention_days,
                          "consent_notice_version": get_settings().biometric_consent_notice_version},
        "categories": [c.value for c in InsuranceCategory],
        "document_types": [d.value for d in DocumentType],
        "required_documents": {c.value: [d.value for d in docs] for c, docs in REQUIRED_DOCUMENTS.items()},
        "conditional_documents": {c.value: [{"keywords": list(k), "document_type": d.value, "reason": r} for k, d, r in rules]
                                  for c, rules in CONDITIONAL_DOCUMENTS.items()},
        "llm": {"provider": provider, "model": model},
    }
