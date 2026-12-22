from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import (
    ConsentPurpose,
    Gender,
    IdentityStatus,
    InsuranceCategory,
    PhotoOutcome,
    ReviewStatus,
)
from app.schemas.common import ORMModel


class CustomerBase(BaseModel):
    full_name: str = Field(min_length=2, max_length=255)
    date_of_birth: date | None = None
    gender: Gender | None = None
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32, pattern=r"^[+\d\s()-]*$")
    address_line: str | None = Field(default=None, max_length=512)
    city: str | None = Field(default=None, max_length=128)
    state: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=16)

    @field_validator("date_of_birth")
    @classmethod
    def dob_in_past(cls, v: date | None) -> date | None:
        if v and v >= date.today():
            raise ValueError("date of birth must be in the past")
        return v


class CustomerCreate(CustomerBase):
    # Accepted on input, validated, then stored only as masked value + fingerprint.
    aadhaar_number: str | None = Field(default=None, max_length=20)
    pan_number: str | None = Field(default=None, max_length=12)
    biometric_consent: bool = False  # staff confirms the customer has given informed consent
    consent_method: str = Field(default="signed_form", max_length=64)


class CustomerUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=255)
    date_of_birth: date | None = None
    gender: Gender | None = None
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32, pattern=r"^[+\d\s()-]*$")
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    aadhaar_number: str | None = Field(default=None, max_length=20)
    pan_number: str | None = Field(default=None, max_length=12)


class ConsentCreate(BaseModel):
    purpose: ConsentPurpose = ConsentPurpose.BIOMETRIC_PHOTO_VERIFICATION
    method: str = Field(default="signed_form", max_length=64)
    customer_informed: bool = Field(description="Staff attests the customer read the consent notice")

    @field_validator("customer_informed")
    @classmethod
    def must_be_informed(cls, v: bool) -> bool:
        if not v:
            raise ValueError("consent can only be recorded after the customer has been informed")
        return v


class ConsentOut(ORMModel):
    id: uuid.UUID
    purpose: ConsentPurpose
    notice_version: str
    method: str
    granted_at: datetime
    withdrawn_at: datetime | None
    active: bool


class CustomerListItem(ORMModel):
    id: uuid.UUID
    customer_number: str
    full_name: str
    date_of_birth: date | None
    gender: Gender | None = None
    email: str | None
    phone: str | None
    city: str | None
    created_at: datetime
    policy_count: int = 0
    claim_count: int = 0
    biometric_consent: bool = False


class CustomerPolicySummary(ORMModel):
    id: uuid.UUID
    policy_number: str
    category: InsuranceCategory
    product_name: str
    start_date: date
    end_date: date
    is_active: bool


class CustomerClaimSummary(ORMModel):
    id: uuid.UUID
    claim_number: str
    category: InsuranceCategory
    status: str
    claim_amount: Decimal
    incident_date: date


class CustomerDetail(CustomerListItem):
    address_line: str | None
    state: str | None
    postal_code: str | None
    identifiers: dict[str, Any]  # masked values only
    consents: list[ConsentOut]
    policies: list[CustomerPolicySummary]
    claims: list[CustomerClaimSummary]


# ---------------------------------------------------------------- verification results
class IdentityVerificationOut(ORMModel):
    id: uuid.UUID
    claim_id: uuid.UUID | None  # None only for applicant runs, which the claims endpoints never return
    version: int
    status: IdentityStatus
    summary: str
    reference: dict[str, Any]
    name_comparisons: list[dict[str, Any]]
    dob_comparisons: list[dict[str, Any]]
    document_numbers: list[dict[str, Any]]
    missing: list[dict[str, Any]]
    created_at: datetime


class PhotoVerificationRequest(BaseModel):
    reference_document_id: uuid.UUID | None = None
    photo_document_id: uuid.UUID | None = None


class PhotoReview(BaseModel):
    decision: ReviewStatus
    note: str = Field(min_length=10, max_length=2000)

    @field_validator("decision")
    @classmethod
    def final_only(cls, v: ReviewStatus) -> ReviewStatus:
        if v not in (ReviewStatus.CONFIRMED, ReviewStatus.REJECTED):
            raise ValueError("decision must be 'confirmed' or 'rejected'")
        return v


class PhotoVerificationOut(ORMModel):
    id: uuid.UUID
    claim_id: uuid.UUID
    reference_document_id: uuid.UUID | None
    photo_document_id: uuid.UUID | None
    provider: str
    provider_model: str | None
    outcome: PhotoOutcome
    similarity: float | None
    threshold: float | None
    inconclusive_margin: float | None
    reference_face: dict[str, Any]
    photo_face: dict[str, Any]
    limitations: list[str]
    review_status: ReviewStatus
    review_note: str | None
    reviewed_at: datetime | None
    purge_after: datetime | None
    purged_at: datetime | None
    created_at: datetime
    images_available: bool = False  # face crops still retained AND caller may view them
