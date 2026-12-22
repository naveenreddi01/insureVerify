"""Schemas for applicants, applications and medical assessments."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, computed_field, model_validator

from app.models.enums import (
    ApplicantIdentityOutcome,
    ApplicationStatus,
    IdentityStatus,
    DataQualityIssueType,
    DataQualityStatus,
    Severity,
    Gender,
    InsuranceCategory,
    MedicalAssessmentStatus,
    ReviewStatus,
    TestFailureType,
    TestValidationStatus,
)
from app.schemas.claim import DocumentOut
from app.schemas.common import ORMModel
from app.schemas.customer import CustomerCreate


class ProductOut(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    category: InsuranceCategory
    description: str
    is_active: bool
    medical_requirements: dict[str, Any] | None = None


class MedicalRequirementsUpdate(BaseModel):
    """Medical requirements for a product, entered by an authorised person together with their source.
    ``required_tests`` holds test codes (e.g. ``creatinine``, ``hba1c``) and optionally ``ecg``;
    ``null`` removes the configuration (missing tests are then not determined)."""

    required_tests: list[str] | None = Field(default=None, max_length=100)
    source: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def clean_codes(self) -> MedicalRequirementsUpdate:
        if self.required_tests is not None:
            codes = [c.strip().lower() for c in self.required_tests]
            bad = [c for c in codes if not re.fullmatch(r"[a-z0-9_]{1,64}", c)]
            if bad:
                raise ValueError(f"invalid test codes: {', '.join(bad)} (use lower-case codes such as 'creatinine')")
            if len(set(codes)) != len(codes):
                raise ValueError("required_tests contains duplicates")
            self.required_tests = codes
        return self


class ApplicantCreate(BaseModel):
    """Register an applicant for a product. Either reference an existing customer or create one."""

    customer_id: uuid.UUID | None = None
    customer: CustomerCreate | None = None
    product_code: str = Field(min_length=1, max_length=64)
    policy_number: str | None = Field(default=None, max_length=64)
    declared_age: int | None = Field(default=None, ge=0, le=125)
    claim_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def one_customer_source(self) -> ApplicantCreate:
        if (self.customer_id is None) == (self.customer is None):
            raise ValueError("provide exactly one of customer_id or customer")
        return self


class ApplicantCustomer(ORMModel):
    id: uuid.UUID
    customer_number: str
    full_name: str
    date_of_birth: date | None
    gender: Gender | None = None


class AssessmentSummary(ORMModel):
    id: uuid.UUID
    version: int
    status: MedicalAssessmentStatus
    started_at: datetime
    finished_at: datetime | None


class ApplicationOut(ORMModel):
    id: uuid.UUID
    reference: str
    status: ApplicationStatus
    customer: ApplicantCustomer
    product: ProductOut
    policy_number: str | None
    declared_age: int | None
    claim_id: uuid.UUID | None
    created_at: datetime
    document_count: int = 0
    latest_assessment: AssessmentSummary | None = None


class ApplicationDetail(ApplicationOut):
    documents: list[DocumentOut] = []
    assessments: list[AssessmentSummary] = []


class MedicalAssessmentCreate(BaseModel):
    application_id: uuid.UUID


class ValidationSummary(BaseModel):
    """Reference-range validation counts. Validation is not eligibility: a FAIL never rejects an applicant."""

    total: int
    passed: int
    failed: int
    below_range: int
    above_range: int
    unable_to_validate: int
    not_validated: int
    pending_review: int
    findings: int
    by_code: dict[str, int]


class ApplicantIdentityItem(BaseModel):
    """One applicant identity verification run (history entry)."""

    id: uuid.UUID
    application_id: uuid.UUID
    assessment_id: uuid.UUID | None
    version: int
    outcome: ApplicantIdentityOutcome
    reason: str | None
    review_status: ReviewStatus | None
    discrepancy_count: int = 0
    missing_required: int = 0
    created_at: datetime


class ApplicantIdentityOut(ApplicantIdentityItem):
    """Full result: per-field comparison of registration vs identity document vs medical and laboratory
    reports, each value with its source document, page and OCR confidence. Identity numbers are masked
    and withheld entirely from users without biometric:view."""

    status: IdentityStatus
    summary: str
    reference: dict[str, Any]
    field_results: list[dict[str, Any]]
    discrepancies: list[dict[str, Any]]
    missing: list[dict[str, Any]]
    name_comparisons: list[dict[str, Any]]
    dob_comparisons: list[dict[str, Any]]
    document_numbers: list[dict[str, Any]]
    reused: bool = False


class DataQualitySummary(BaseModel):
    """Reliability of the medical evidence read. Not an eligibility outcome."""

    status: DataQualityStatus | None
    total_issues: int
    high: int
    medium: int
    low: int
    pending_review: int
    by_type: dict[str, int]
    min_ocr_confidence: float | None = None
    requirements: dict[str, Any] | None = None


class DataQualityIssueOut(ORMModel):
    id: uuid.UUID
    application_id: uuid.UUID
    assessment_id: uuid.UUID
    test_result_id: uuid.UUID | None
    document_id: uuid.UUID | None
    page: int | None
    issue_type: DataQualityIssueType
    severity: Severity
    test_code: str | None
    test_name: str | None
    message: str
    details: dict[str, Any]
    review_status: ReviewStatus
    created_at: datetime
    updated_at: datetime


class MedicalAssessmentOut(ORMModel):
    id: uuid.UUID
    application_id: uuid.UUID
    version: int
    status: MedicalAssessmentStatus
    input_fingerprint: str
    stages: dict[str, Any]
    extraction: dict[str, Any]
    error: str | None
    started_at: datetime
    finished_at: datetime | None
    test_counts: dict[str, int] = {}
    validation_summary: ValidationSummary | None = None
    data_quality_status: DataQualityStatus | None = None
    data_quality: DataQualitySummary | None = None
    reused: bool = False  # true when identical inputs returned an existing assessment


class TestResultOut(ORMModel):
    id: uuid.UUID
    assessment_id: uuid.UUID
    application_id: uuid.UUID
    document_id: uuid.UUID | None
    page: int | None
    section: str
    test_code: str
    test_name: str
    value_text: str | None
    value: Decimal | None
    unit: str | None
    result_type: str
    reference_text: str | None
    reference_min: Decimal | None
    reference_max: Decimal | None
    reference_min_inclusive: bool
    reference_max_inclusive: bool
    reference_unit: str | None
    source_line: str | None
    extraction_method: str
    extraction_confidence: float
    notes: list[str]
    validation_status: TestValidationStatus | None
    failure_type: TestFailureType | None
    validation_code: str | None = None
    reason: str | None
    review_status: ReviewStatus | None = None
    validated_at: datetime | None

    @computed_field  # the spec's name for the reason of a FAIL; null for PASS and UNABLE_TO_VALIDATE
    @property
    def failure_reason(self) -> str | None:
        return self.reason if self.validation_status == TestValidationStatus.FAIL else None


class ValidationFindingOut(ORMModel):
    id: uuid.UUID
    application_id: uuid.UUID
    applicant_id: uuid.UUID
    assessment_id: uuid.UUID
    test_result_id: uuid.UUID
    document_id: uuid.UUID | None
    page: int | None
    test_code: str
    test_name: str
    value_text: str | None
    value: Decimal | None
    unit: str | None
    reference_text: str | None
    reference_min: Decimal | None
    reference_max: Decimal | None
    validation_status: TestValidationStatus
    failure_type: TestFailureType
    failure_reason: str
    review_status: ReviewStatus
    created_at: datetime
    updated_at: datetime
