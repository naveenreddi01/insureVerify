"""Authentication (Microsoft Entra ID / dev mode) and role-based access control.

Entra mode validates v2 access tokens issued for the API app registration and maps
Entra *App Roles* (``roles`` claim) to :class:`UserRole`. Dev mode trusts an
``X-Dev-User`` header (email) so the stack runs locally without a tenant; it is
refused when ``ENVIRONMENT=production``.
"""
from __future__ import annotations

import logging
from enum import StrEnum
from functools import lru_cache

import jwt
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models import User, UserRole

log = logging.getLogger(__name__)


class Permission(StrEnum):
    CLAIM_READ = "claim:read"
    CLAIM_WRITE = "claim:write"
    DOCUMENT_UPLOAD = "document:upload"
    ASSESSMENT_RUN = "assessment:run"
    DECISION_MAKE = "decision:make"
    POLICY_MANAGE = "policy:manage"
    AUDIT_READ = "audit:read"
    USER_MANAGE = "user:manage"
    CUSTOMER_READ = "customer:read"
    CUSTOMER_WRITE = "customer:write"
    # Viewing identity documents / face images (biometric data). Granted narrowly and audited.
    BIOMETRIC_VIEW = "biometric:view"
    # Running and confirming/rejecting photo verification results.
    BIOMETRIC_REVIEW = "biometric:review"
    # Medical data (test results, ECG findings, medical documents). Special-category data: granted narrowly.
    MEDICAL_READ = "medical:read"
    # Commenting on / reviewing medical findings and recording value corrections.
    MEDICAL_REVIEW = "medical:review"
    # Final underwriting decisions on applications (approve / reject / request tests ...).
    UNDERWRITING_DECIDE = "underwriting:decide"
    # Publishing insurance-product underwriting rule versions.
    RULES_MANAGE = "rules:manage"


ROLE_PERMISSIONS: dict[UserRole, set[Permission]] = {
    UserRole.ADMIN: set(Permission),
    UserRole.CLAIMS_OFFICER: {
        Permission.POLICY_MANAGE,
        Permission.CUSTOMER_READ,
        Permission.CUSTOMER_WRITE,
        Permission.BIOMETRIC_VIEW,
        Permission.BIOMETRIC_REVIEW,
        Permission.CLAIM_READ,
        Permission.CLAIM_WRITE,
        Permission.DOCUMENT_UPLOAD,
        Permission.ASSESSMENT_RUN,
        Permission.DECISION_MAKE,
        Permission.AUDIT_READ,
        Permission.MEDICAL_READ,
        Permission.MEDICAL_REVIEW,
        Permission.UNDERWRITING_DECIDE,
    },
    UserRole.UNDERWRITER: {
        Permission.CLAIM_READ,
        Permission.CUSTOMER_READ,
        Permission.CUSTOMER_WRITE,
        Permission.DOCUMENT_UPLOAD,
        Permission.ASSESSMENT_RUN,
        Permission.MEDICAL_READ,
        Permission.MEDICAL_REVIEW,
        Permission.UNDERWRITING_DECIDE,
        Permission.BIOMETRIC_VIEW,
        Permission.BIOMETRIC_REVIEW,
        Permission.AUDIT_READ,
    },
    # Analysts register applicants, upload and start assessments, but do not see medical results.
    UserRole.CLAIMS_ANALYST: {
        Permission.POLICY_MANAGE,
        Permission.CUSTOMER_READ,
        Permission.CUSTOMER_WRITE,
        Permission.BIOMETRIC_VIEW,
        Permission.CLAIM_READ,
        Permission.CLAIM_WRITE,
        Permission.DOCUMENT_UPLOAD,
        Permission.ASSESSMENT_RUN,
    },
    UserRole.FRAUD_INVESTIGATOR: {Permission.CLAIM_READ, Permission.CUSTOMER_READ, Permission.ASSESSMENT_RUN,
                                  Permission.AUDIT_READ, Permission.BIOMETRIC_VIEW, Permission.BIOMETRIC_REVIEW,
                                  Permission.MEDICAL_READ},
    # Auditors and viewers see verification *outcomes* but never identity documents or face images.
    UserRole.AUDITOR: {Permission.CLAIM_READ, Permission.CUSTOMER_READ, Permission.AUDIT_READ},
    UserRole.VIEWER: {Permission.CLAIM_READ, Permission.CUSTOMER_READ},
}

# Entra App Role value -> internal role. Configure these values in the app registration manifest.
ENTRA_ROLE_MAP = {
    "InsureVerify.Admin": UserRole.ADMIN,
    "InsureVerify.ClaimsOfficer": UserRole.CLAIMS_OFFICER,
    "InsureVerify.Underwriter": UserRole.UNDERWRITER,
    "InsureVerify.ClaimsAnalyst": UserRole.CLAIMS_ANALYST,
    "InsureVerify.FraudInvestigator": UserRole.FRAUD_INVESTIGATOR,
    "InsureVerify.Auditor": UserRole.AUDITOR,
    "InsureVerify.Viewer": UserRole.VIEWER,
}
_ROLE_PRECEDENCE = list(ENTRA_ROLE_MAP.values())


def has_permission(user: User, perm: Permission) -> bool:
    return perm in ROLE_PERMISSIONS.get(user.role, set())


@lru_cache
def _jwks_client(tenant_id: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys")


def _validate_entra_token(token: str, settings: Settings) -> dict:
    if not (settings.entra_tenant_id and settings.entra_client_id):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Entra ID is not configured")
    issuer = settings.entra_issuer or f"https://login.microsoftonline.com/{settings.entra_tenant_id}/v2.0"
    try:
        key = _jwks_client(settings.entra_tenant_id).get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=[settings.entra_client_id, f"api://{settings.entra_client_id}"],
            issuer=issuer,
        )
    except jwt.PyJWTError as exc:
        log.info("Rejected token: %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc


def _role_from_claims(claims: dict) -> UserRole:
    roles = {ENTRA_ROLE_MAP[r] for r in claims.get("roles", []) if r in ENTRA_ROLE_MAP}
    for role in _ROLE_PRECEDENCE:
        if role in roles:
            return role
    return UserRole.VIEWER


def get_current_user(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    authorization: str | None = Header(default=None),
    x_dev_user: str | None = Header(default=None),
) -> User:
    if settings.auth_mode == "dev":
        if settings.environment == "production":
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Dev auth is disabled in production")
        email = (x_dev_user or "officer@insureverify.dev").strip().lower()
        user = db.scalar(select(User).where(User.email == email))
        if user is None or not user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Unknown dev user {email}")
        return user

    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    claims = _validate_entra_token(authorization.split(" ", 1)[1], settings)
    oid = claims.get("oid")
    if not oid:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token has no object id")
    email = (claims.get("preferred_username") or claims.get("email") or f"{oid}@entra").lower()
    role = _role_from_claims(claims)

    user = db.scalar(select(User).where(User.entra_object_id == oid))
    if user is None:
        user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, display_name=claims.get("name", email), entra_object_id=oid, role=role)
        db.add(user)
    else:
        # Entra is the source of truth for role assignment.
        user.entra_object_id, user.role = oid, role
        user.display_name = claims.get("name", user.display_name)
    db.commit()
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "User is disabled")
    return user


def require(*perms: Permission):
    """Dependency requiring every given permission."""
    def _dep(user: User = Depends(get_current_user)) -> User:
        for perm in perms:
            if not has_permission(user, perm):
                raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {perm.value}")
        return user

    return _dep
