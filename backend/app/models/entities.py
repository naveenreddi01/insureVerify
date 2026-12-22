"""SQLAlchemy ORM entities."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base
from app.models.enums import (
    ApplicantIdentityOutcome,
    ApplicationStatus,
    DataQualityIssueType,
    DataQualityStatus,
    Gender,
    MedicalAssessmentStatus,
    TestFailureType,
    TestValidationStatus,
    ClaimStatus,
    ConsentPurpose,
    IdentityStatus,
    PhotoOutcome,
    ReviewStatus,
    DocumentStatus,
    DocumentType,
    FindingKind,
    InsuranceCategory,
    OfficerDecision,
    Recommendation,
    Severity,
    UserRole,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _enum(e):  # store enum *values* as plain strings, portable across PG/SQLite
    return Enum(e, values_callable=lambda x: [m.value for m in x], native_enum=False, length=48)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(_enum(UserRole), default=UserRole.VIEWER)
    entra_object_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class InsurancePolicy(TimestampMixin, Base):
    __tablename__ = "insurance_policies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)
    policy_number: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    category: Mapped[InsuranceCategory] = mapped_column(_enum(InsuranceCategory), index=True)
    product_name: Mapped[str] = mapped_column(String(255))
    holder_name: Mapped[str] = mapped_column(String(255))
    holder_dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    sum_insured: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    deductible: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    premium_paid: Mapped[bool] = mapped_column(Boolean, default=True)
    # Product terms: waiting periods, exclusions, sub-limits, covered perils, insured asset ids.
    terms: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    claims: Mapped[list[Claim]] = relationship(back_populates="policy")
    customer: Mapped[Customer | None] = relationship(back_populates="policies")


class Claim(TimestampMixin, Base):
    __tablename__ = "claims"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_number: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    category: Mapped[InsuranceCategory] = mapped_column(_enum(InsuranceCategory), index=True)
    status: Mapped[ClaimStatus] = mapped_column(_enum(ClaimStatus), default=ClaimStatus.SUBMITTED, index=True)

    policy_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("insurance_policies.id"), nullable=True)
    policy_number: Mapped[str] = mapped_column(String(64), index=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)

    claimant_name: Mapped[str] = mapped_column(String(255), index=True)
    claimant_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claimant_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    incident_date: Mapped[date] = mapped_column(Date)
    claim_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    description: Mapped[str] = mapped_column(Text, default="")
    # Category-specific attributes: hospital, diagnosis, vehicle_registration, trip dates, address...
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    latest_recommendation: Mapped[Recommendation | None] = mapped_column(_enum(Recommendation), nullable=True)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    policy: Mapped[InsurancePolicy | None] = relationship(back_populates="claims")
    customer: Mapped[Customer | None] = relationship(back_populates="claims")
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    assigned_to: Mapped[User | None] = relationship(foreign_keys=[assigned_to_id])
    documents: Mapped[list[ClaimDocument]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="ClaimDocument.created_at"
    )
    assessments: Mapped[list[Assessment]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="Assessment.version.desc()"
    )
    decisions: Mapped[list[ClaimDecision]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="ClaimDecision.created_at.desc()"
    )


class ClaimDocument(TimestampMixin, Base):
    """An uploaded document. Belongs to exactly one claim *or* one underwriting application
    (the table keeps its original name so the claims module is unaffected)."""

    __tablename__ = "claim_documents"
    __table_args__ = (
        CheckConstraint("(claim_id IS NULL) <> (application_id IS NULL)", name="ck_claim_documents_one_owner"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True, nullable=True)
    application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE", name="fk_claim_documents_application_id"), index=True, nullable=True)
    document_type: Mapped[DocumentType] = mapped_column(_enum(DocumentType))
    detected_type: Mapped[DocumentType | None] = mapped_column(_enum(DocumentType), nullable=True)
    classification_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    category_hint: Mapped[InsuranceCategory | None] = mapped_column(_enum(InsuranceCategory), nullable=True)
    original_filename: Mapped[str] = mapped_column(String(512))
    storage_key: Mapped[str] = mapped_column(String(1024))
    content_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[DocumentStatus] = mapped_column(_enum(DocumentStatus), default=DocumentStatus.UPLOADED)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ocr_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # OCR text per page (1-based order). Lets later stages cite the exact source page.
    page_texts: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # Per page: {"page", "source": text_layer|ocr|none, "confidence", "chars", "detected_type"}.
    page_meta: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    extracted_fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    forensics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    claim: Mapped[Claim | None] = relationship(back_populates="documents")
    application: Mapped[Application | None] = relationship(back_populates="documents")


class Assessment(TimestampMixin, Base):
    """One run of the AI verification workflow. Advisory output for the claims officer."""

    __tablename__ = "assessments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    recommendation: Mapped[Recommendation] = mapped_column(_enum(Recommendation))
    confidence: Mapped[float] = mapped_column(Float)
    risk_score: Mapped[float] = mapped_column(Float)
    summary: Mapped[str] = mapped_column(Text)
    rationale: Mapped[list[str]] = mapped_column(JSON, default=list)
    policy_checks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    required_documents: Mapped[list[str]] = mapped_column(JSON, default=list)
    recommended_payable_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    llm_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    workflow_trace: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    triggered_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    claim: Mapped[Claim] = relationship(back_populates="assessments")
    findings: Mapped[list[Finding]] = relationship(back_populates="assessment", cascade="all, delete-orphan")


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assessment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"), index=True)
    kind: Mapped[FindingKind] = mapped_column(_enum(FindingKind))
    severity: Mapped[Severity] = mapped_column(_enum(Severity))
    code: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    detail: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(64))

    assessment: Mapped[Assessment] = relationship(back_populates="findings")


class ClaimDecision(TimestampMixin, Base):
    """Final human decision. AI recommendation at the time is snapshotted for audit."""

    __tablename__ = "claim_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    assessment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("assessments.id"), nullable=True)
    decision: Mapped[OfficerDecision] = mapped_column(_enum(OfficerDecision))
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    ai_recommendation: Mapped[Recommendation | None] = mapped_column(_enum(Recommendation), nullable=True)
    overrides_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    decided_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))

    claim: Mapped[Claim] = relationship(back_populates="decisions")
    decided_by: Mapped[User] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(255), default="system")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


# ============================================================================ Phase 1: customers & identity
class Customer(TimestampMixin, Base):
    """Insured person / applicant. Government ID numbers are never stored in clear:
    ``identifiers`` holds {type: {"masked": "XXXX XXXX 1234", "sha256": ...}}."""

    __tablename__ = "customers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    customer_number: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), index=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    gender: Mapped[Gender | None] = mapped_column(_enum(Gender), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    address_line: Mapped[str | None] = mapped_column(String(512), nullable=True)
    city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    state: Mapped[str | None] = mapped_column(String(128), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    identifiers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    policies: Mapped[list[InsurancePolicy]] = relationship(back_populates="customer")
    claims: Mapped[list[Claim]] = relationship(back_populates="customer")
    consents: Mapped[list[Consent]] = relationship(back_populates="customer", cascade="all, delete-orphan",
                                                   order_by="Consent.granted_at.desc()")


class Consent(Base):
    """Informed consent record. Biometric processing requires an active (not withdrawn) consent."""

    __tablename__ = "consents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[ConsentPurpose] = mapped_column(_enum(ConsentPurpose))
    notice_version: Mapped[str] = mapped_column(String(32))
    method: Mapped[str] = mapped_column(String(64))  # e.g. "signed_form", "in_app_checkbox", "recorded_verbal"
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    captured_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    customer: Mapped[Customer] = relationship(back_populates="consents")

    @property
    def active(self) -> bool:
        return self.withdrawn_at is None


class IdentityVerification(TimestampMixin, Base):
    """An identity verification run for a claim, or (Phase 5) for an underwriting application.
    Exactly one owner. Runs are versioned per owner and never overwritten, so history is kept.
    Applicant runs also carry ``outcome`` (MATCH / PARTIAL_MATCH / MISMATCH / UNABLE_TO_VERIFY /
    MANUAL_REVIEW_REQUIRED), per-field results with sources, discrepancies and an input fingerprint
    for idempotency; ``status`` is kept for claims compatibility."""

    __tablename__ = "identity_verifications"
    __table_args__ = (
        CheckConstraint("(claim_id IS NULL) <> (application_id IS NULL)", name="ck_identity_verifications_one_owner"),
        UniqueConstraint("application_id", "input_fingerprint", name="uq_identity_verification_inputs"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True, nullable=True)
    application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE", name="fk_identity_verifications_application_id"), index=True, nullable=True)
    assessment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("medical_assessments.id", ondelete="SET NULL", name="fk_identity_verifications_assessment_id"), nullable=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[IdentityStatus] = mapped_column(_enum(IdentityStatus))
    summary: Mapped[str] = mapped_column(Text)
    reference: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # identity the documents are compared to
    name_comparisons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    dob_comparisons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    document_numbers: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    missing: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    triggered_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # ---- applicant verification (application_id set)
    outcome: Mapped[ApplicantIdentityOutcome | None] = mapped_column(_enum(ApplicantIdentityOutcome), nullable=True, index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    field_results: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    discrepancies: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    input_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    review_status: Mapped[ReviewStatus | None] = mapped_column(_enum(ReviewStatus), nullable=True)


class PhotoVerification(TimestampMixin, Base):
    """Result of comparing a face on an identity document with a submitted customer photograph.
    Face embeddings are never stored. Face crops are kept only until ``purge_after``."""

    __tablename__ = "photo_verifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    reference_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claim_documents.id", ondelete="SET NULL"), nullable=True)
    photo_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claim_documents.id", ondelete="SET NULL"), nullable=True)
    consent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("consents.id"), nullable=True)
    provider: Mapped[str] = mapped_column(String(64))
    provider_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    outcome: Mapped[PhotoOutcome] = mapped_column(_enum(PhotoOutcome))
    similarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    inconclusive_margin: Mapped[float | None] = mapped_column(Float, nullable=True)
    reference_face: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # detection + quality, no pixels
    photo_face: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    limitations: Mapped[list[str]] = mapped_column(JSON, default=list)
    reference_crop_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    photo_crop_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    purge_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_status: Mapped[ReviewStatus] = mapped_column(_enum(ReviewStatus), default=ReviewStatus.PENDING)
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    triggered_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)


# ============================================================================ medical underwriting
class InsuranceProduct(TimestampMixin, Base):
    __tablename__ = "insurance_products"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[InsuranceCategory] = mapped_column(_enum(InsuranceCategory))
    description: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Configured medical requirements entered by an authorised person, never inferred:
    # {"version", "required_tests": [test codes | "ecg"], "source", "updated_at", "updated_by_id"}.
    # NULL, or required_tests NULL, means "not configured": missing tests are then not determined.
    medical_requirements: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class Application(TimestampMixin, Base):
    """One underwriting case for an applicant (customer) and an insurance product."""

    __tablename__ = "applications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("insurance_products.id"), index=True)
    policy_number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claims.id", ondelete="SET NULL"), nullable=True)
    declared_age: Mapped[int | None] = mapped_column(Integer, nullable=True)  # as stated at registration
    status: Mapped[ApplicationStatus] = mapped_column(_enum(ApplicationStatus), default=ApplicationStatus.REGISTERED, index=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    customer: Mapped[Customer] = relationship()
    product: Mapped[InsuranceProduct] = relationship()
    documents: Mapped[list[ClaimDocument]] = relationship(back_populates="application", cascade="all, delete-orphan",
                                                          order_by="ClaimDocument.created_at")
    assessments: Mapped[list[MedicalAssessment]] = relationship(back_populates="application", cascade="all, delete-orphan",
                                                                order_by="MedicalAssessment.version.desc()")


class MedicalAssessment(TimestampMixin, Base):
    """One execution of the medical verification workflow. ``input_fingerprint`` (documents'
    SHA-256 + rule version) makes re-submitting identical inputs idempotent."""

    __tablename__ = "medical_assessments"
    __table_args__ = (UniqueConstraint("application_id", "input_fingerprint", name="uq_medical_assessment_inputs"),
                      UniqueConstraint("application_id", "version", name="uq_medical_assessment_version"))

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[MedicalAssessmentStatus] = mapped_column(_enum(MedicalAssessmentStatus), default=MedicalAssessmentStatus.RUNNING)
    input_fingerprint: Mapped[str] = mapped_column(String(64))
    stages: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # stage -> {status, started_at, finished_at, error}
    extraction: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # applicant fields, ECG text, per-document notes
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    triggered_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # Reliability of the evidence read (Phase 4). Not an eligibility outcome.
    data_quality_status: Mapped[DataQualityStatus | None] = mapped_column(_enum(DataQualityStatus), nullable=True, index=True)

    application: Mapped[Application] = relationship(back_populates="assessments")
    test_results: Mapped[list[MedicalTestResult]] = relationship(back_populates="assessment", cascade="all, delete-orphan",
                                                                 order_by="MedicalTestResult.position")
    data_quality_issues: Mapped[list[MedicalDataQualityIssue]] = relationship(back_populates="assessment",
                                                                              cascade="all, delete-orphan")


class MedicalTestResult(Base):
    """One extracted test value with the reference interval printed on the report. Validation
    columns are filled by the deterministic reference-range validator."""

    __tablename__ = "medical_test_results"
    __table_args__ = (UniqueConstraint("assessment_id", "dedupe_key", name="uq_medical_test_result"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assessment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medical_assessments.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claim_documents.id", ondelete="SET NULL"), nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(160))  # document:page:test_code:occurrence
    position: Mapped[int] = mapped_column(Integer, default=0)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section: Mapped[str] = mapped_column(String(16))  # lab | vital | derived
    test_code: Mapped[str] = mapped_column(String(64), index=True)
    test_name: Mapped[str] = mapped_column(String(255))
    value_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reference_text: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reference_min: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    reference_max: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    # "< 200" on a report excludes 200 itself; "0.2 - 1.2" and "up to 1.2" include the bounds.
    reference_min_inclusive: Mapped[bool] = mapped_column(Boolean, default=True)
    reference_max_inclusive: Mapped[bool] = mapped_column(Boolean, default=True)
    reference_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(32), default="pattern")
    extraction_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    result_type: Mapped[str] = mapped_column(String(16), default="numeric")  # numeric | qualitative | range | bound
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)  # how the value/interval was read; never silent
    validation_status: Mapped[TestValidationStatus | None] = mapped_column(_enum(TestValidationStatus), nullable=True, index=True)
    failure_type: Mapped[TestFailureType | None] = mapped_column(_enum(TestFailureType), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Machine-readable cause of the outcome (WITHIN_RANGE, BELOW_RANGE, MISSING_VALUE, UNIT_MISMATCH, ...).
    validation_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # PASS needs no review; FAIL and UNABLE_TO_VALIDATE wait for a medical reviewer.
    review_status: Mapped[ReviewStatus | None] = mapped_column(_enum(ReviewStatus), nullable=True, index=True)
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    assessment: Mapped[MedicalAssessment] = relationship(back_populates="test_results")
    finding: Mapped[MedicalValidationFinding | None] = relationship(back_populates="test_result", cascade="all, delete-orphan",
                                                                    uselist=False)
    quality_issues: Mapped[list[MedicalDataQualityIssue]] = relationship(back_populates="test_result",
                                                                         cascade="all, delete-orphan")


class MedicalValidationFinding(TimestampMixin, Base):
    """A registered failure: one row per FAIL test result. The extracted values are copied at
    registration time so the finding stays meaningful even if later reviewed or corrected; the
    original test result row is never modified by registration."""

    __tablename__ = "medical_validation_findings"
    __table_args__ = (UniqueConstraint("test_result_id", name="uq_medical_validation_finding_result"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    applicant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), index=True)
    assessment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medical_assessments.id", ondelete="CASCADE"), index=True)
    test_result_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medical_test_results.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claim_documents.id", ondelete="SET NULL"), nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    test_code: Mapped[str] = mapped_column(String(64), index=True)
    test_name: Mapped[str] = mapped_column(String(255))
    value_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reference_text: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reference_min: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    reference_max: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    validation_status: Mapped[TestValidationStatus] = mapped_column(_enum(TestValidationStatus))
    failure_type: Mapped[TestFailureType] = mapped_column(_enum(TestFailureType), index=True)
    failure_reason: Mapped[str] = mapped_column(Text)
    review_status: Mapped[ReviewStatus] = mapped_column(_enum(ReviewStatus), default=ReviewStatus.PENDING, index=True)

    test_result: Mapped[MedicalTestResult] = relationship(back_populates="finding")


class MedicalDataQualityIssue(TimestampMixin, Base):
    """A reason why part of the medical evidence cannot be relied on as read (unreadable page or
    value, low OCR confidence, missing value or interval, incompatible units, incomplete report,
    missing required test). Every issue keeps its source and waits for manual review. Issues are
    upserted by ``dedupe_key`` so re-running never duplicates them."""

    __tablename__ = "medical_data_quality_issues"
    __table_args__ = (UniqueConstraint("assessment_id", "dedupe_key", name="uq_medical_data_quality_issue"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    assessment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medical_assessments.id", ondelete="CASCADE"), index=True)
    test_result_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("medical_test_results.id", ondelete="CASCADE"),
                                                             nullable=True, index=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claim_documents.id", ondelete="SET NULL"), nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(200))
    issue_type: Mapped[DataQualityIssueType] = mapped_column(_enum(DataQualityIssueType), index=True)
    severity: Mapped[Severity] = mapped_column(_enum(Severity), index=True)
    test_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    test_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    review_status: Mapped[ReviewStatus] = mapped_column(_enum(ReviewStatus), default=ReviewStatus.PENDING, index=True)

    assessment: Mapped[MedicalAssessment] = relationship(back_populates="data_quality_issues")
    test_result: Mapped[MedicalTestResult | None] = relationship(back_populates="quality_issues")
