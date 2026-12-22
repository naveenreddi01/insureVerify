from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import (
    ClaimStatus,
    DocumentStatus,
    DocumentType,
    FindingKind,
    InsuranceCategory,
    OfficerDecision,
    Recommendation,
    Severity,
    UserRole,
)
from app.schemas.common import ORMModel


class UserOut(ORMModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: UserRole


# ---------- Policies ----------
class PolicyBase(BaseModel):
    customer_id: uuid.UUID | None = None
    policy_number: str = Field(min_length=3, max_length=64)
    category: InsuranceCategory
    product_name: str
    holder_name: str
    holder_dob: date | None = None
    sum_insured: Decimal = Field(gt=0)
    deductible: Decimal = Field(default=Decimal(0), ge=0)
    currency: str = "INR"
    start_date: date
    end_date: date
    is_active: bool = True
    premium_paid: bool = True
    terms: dict[str, Any] = Field(default_factory=dict)


class PolicyCreate(PolicyBase):
    pass


class PolicyOut(PolicyBase, ORMModel):
    id: uuid.UUID


# ---------- Claims ----------
class ClaimBase(BaseModel):
    category: InsuranceCategory
    customer_id: uuid.UUID | None = None
    policy_number: str = Field(min_length=3, max_length=64)
    claimant_name: str = Field(min_length=2, max_length=255)
    claimant_email: EmailStr | None = None
    claimant_phone: str | None = Field(default=None, max_length=32)
    incident_date: date
    claim_amount: Decimal = Field(gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str = Field(default="", max_length=5000)
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("incident_date")
    @classmethod
    def not_in_future(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("incident date cannot be in the future")
        return v


class ClaimCreate(ClaimBase):
    pass


class ClaimUpdate(BaseModel):
    policy_number: str | None = None
    claimant_name: str | None = None
    claimant_email: EmailStr | None = None
    claimant_phone: str | None = None
    incident_date: date | None = None
    claim_amount: Decimal | None = Field(default=None, gt=0)
    description: str | None = None
    details: dict[str, Any] | None = None
    assigned_to_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None


class ClaimListItem(ORMModel):
    id: uuid.UUID
    claim_number: str
    category: InsuranceCategory
    status: ClaimStatus
    policy_number: str
    claimant_name: str
    incident_date: date
    claim_amount: Decimal
    currency: str
    latest_recommendation: Recommendation | None
    risk_score: float | None
    document_count: int = 0
    created_at: datetime
    updated_at: datetime


class DocumentOut(ORMModel):
    id: uuid.UUID
    claim_id: uuid.UUID | None = None
    application_id: uuid.UUID | None = None
    document_type: DocumentType
    detected_type: DocumentType | None
    classification_confidence: float | None = None
    category_hint: InsuranceCategory | None = None
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    status: DocumentStatus
    page_count: int | None
    ocr_provider: str | None
    ocr_confidence: float | None
    extracted_fields: dict[str, Any]
    forensics: dict[str, Any]
    processing_error: str | None
    page_meta: list[dict[str, Any]] | None = None  # per-page source (text layer / OCR) and detected type
    created_at: datetime


class FindingOut(ORMModel):
    id: uuid.UUID
    kind: FindingKind
    severity: Severity
    code: str
    title: str
    detail: str
    evidence: dict[str, Any]
    source: str


class AssessmentOut(ORMModel):
    id: uuid.UUID
    claim_id: uuid.UUID
    version: int
    recommendation: Recommendation
    confidence: float
    risk_score: float
    summary: str
    rationale: list[str]
    policy_checks: list[dict[str, Any]]
    required_documents: list[str]
    recommended_payable_amount: Decimal | None
    llm_provider: str | None
    llm_model: str | None
    workflow_trace: list[dict[str, Any]]
    findings: list[FindingOut]
    created_at: datetime


class DecisionCreate(BaseModel):
    decision: OfficerDecision
    reason: str = Field(min_length=10, max_length=5000)
    approved_amount: Decimal | None = Field(default=None, ge=0)
    acknowledge_ai_override: bool = False


class DecisionOut(ORMModel):
    id: uuid.UUID
    decision: OfficerDecision
    approved_amount: Decimal | None
    reason: str
    ai_recommendation: Recommendation | None
    overrides_ai: bool
    decided_by: UserOut
    created_at: datetime


class CustomerSummary(ORMModel):
    id: uuid.UUID
    customer_number: str
    full_name: str
    date_of_birth: date | None
    biometric_consent: bool = False


class ClaimDetail(ClaimListItem):
    customer: CustomerSummary | None = None
    claimant_email: str | None
    claimant_phone: str | None
    description: str
    details: dict[str, Any]
    approved_amount: Decimal | None
    policy: PolicyOut | None
    documents: list[DocumentOut]
    latest_assessment: AssessmentOut | None = None
    decisions: list[DecisionOut]
    allowed_actions: list[str] = Field(default_factory=list)


class AuditLogOut(ORMModel):
    id: uuid.UUID
    created_at: datetime
    entity_type: str
    entity_id: str
    action: str
    actor_name: str
    data: dict[str, Any]
