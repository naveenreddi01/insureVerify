"""Domain enumerations shared by models, schemas and agents."""
from __future__ import annotations

from enum import StrEnum


class InsuranceCategory(StrEnum):
    HEALTH = "health"
    VEHICLE = "vehicle"
    LIFE = "life"
    TRAVEL = "travel"
    PROPERTY = "property"
    OTHER = "other"


class ClaimStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    UNDER_VERIFICATION = "under_verification"
    AI_ASSESSED = "ai_assessed"
    AWAITING_DOCUMENTS = "awaiting_documents"
    UNDER_INVESTIGATION = "under_investigation"
    APPROVED = "approved"
    REJECTED = "rejected"
    CLOSED = "closed"


FINAL_STATUSES = {ClaimStatus.APPROVED, ClaimStatus.REJECTED, ClaimStatus.CLOSED}


class Recommendation(StrEnum):
    """AI output. Advisory only - never a final decision."""

    APPROVE = "recommended_for_approval"
    REJECT = "recommended_for_rejection"
    INVESTIGATE = "manual_investigation_required"
    MORE_DOCUMENTS = "additional_documents_required"


class OfficerDecision(StrEnum):
    """Final human decisions recorded by an authorised claims officer."""

    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_DOCUMENTS = "request_documents"
    REFER_INVESTIGATION = "refer_investigation"


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


class DocumentType(StrEnum):
    CLAIM_FORM = "claim_form"
    POLICY_DOCUMENT = "policy_document"
    ID_PROOF = "id_proof"
    BANK_DETAILS = "bank_details"
    INVOICE = "invoice"
    # identity
    AADHAAR = "aadhaar"
    PAN_CARD = "pan_card"
    VOTER_ID = "voter_id"
    CUSTOMER_PHOTO = "customer_photo"
    # health
    HOSPITAL_BILL = "hospital_bill"
    DISCHARGE_SUMMARY = "discharge_summary"
    PRESCRIPTION = "prescription"
    LAB_REPORT = "lab_report"
    MEDICAL_REPORT = "medical_report"
    # medical underwriting (applications)
    MEDICAL_EXAMINATION_REPORT = "medical_examination_report"
    ECG_REPORT = "ecg_report"
    # vehicle
    POLICE_REPORT = "police_report"
    REPAIR_ESTIMATE = "repair_estimate"
    VEHICLE_REGISTRATION = "vehicle_registration"
    DRIVING_LICENSE = "driving_license"
    DAMAGE_PHOTO = "damage_photo"
    # life
    DEATH_CERTIFICATE = "death_certificate"
    MEDICAL_CAUSE_OF_DEATH = "medical_cause_of_death"
    NOMINEE_PROOF = "nominee_proof"
    # travel
    TRAVEL_TICKET = "travel_ticket"
    PASSPORT = "passport"
    TRAVEL_DELAY_PROOF = "travel_delay_proof"
    # property
    PROPERTY_OWNERSHIP = "property_ownership"
    LOSS_ASSESSMENT = "loss_assessment"
    FIRE_BRIGADE_REPORT = "fire_brigade_report"
    OTHER = "other"


class FindingKind(StrEnum):
    """Kept deliberately separate so the UI never blurs facts, inconsistencies and fraud signals."""

    VERIFIED_FACT = "verified_fact"
    INCONSISTENCY = "inconsistency"
    FRAUD_INDICATOR = "potential_fraud_indicator"
    POLICY_VIOLATION = "policy_violation"
    MISSING_INFORMATION = "missing_information"
    DATA_QUALITY = "data_quality"


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class UserRole(StrEnum):
    ADMIN = "admin"
    CLAIMS_OFFICER = "claims_officer"  # may record final decisions
    CLAIMS_ANALYST = "claims_analyst"  # creates claims, uploads, runs verification
    FRAUD_INVESTIGATOR = "fraud_investigator"
    UNDERWRITER = "underwriter"  # reviews medical evidence, records underwriting decisions
    AUDITOR = "auditor"  # read-only incl. audit log
    VIEWER = "viewer"


# Documents whose content includes a face image or government identifiers: viewing them needs BIOMETRIC_VIEW.
IDENTITY_DOCUMENT_TYPES = {
    DocumentType.AADHAAR, DocumentType.PAN_CARD, DocumentType.VOTER_ID, DocumentType.PASSPORT,
    DocumentType.DRIVING_LICENSE, DocumentType.ID_PROOF, DocumentType.CUSTOMER_PHOTO,
}
# Documents from which a reference face may be taken for photo verification.
PHOTO_ID_DOCUMENT_TYPES = [DocumentType.AADHAAR, DocumentType.PASSPORT, DocumentType.DRIVING_LICENSE,
                           DocumentType.VOTER_ID, DocumentType.PAN_CARD, DocumentType.ID_PROOF]


class IdentityStatus(StrEnum):
    VERIFIED = "verified"  # all compared identity attributes agree (format checks only - not issuer-verified)
    VERIFIED_WITH_VARIATIONS = "verified_with_variations"  # initials / spelling / partial names, needs no action
    MISMATCH = "mismatch"  # at least one confident disagreement - human review
    INSUFFICIENT = "insufficient"  # required identity evidence missing or unreadable


class MatchLevel(StrEnum):
    EXACT = "exact"
    REORDERED = "reordered"
    INITIALS = "initials"
    SPELLING_VARIANT = "spelling_variant"
    PARTIAL = "partial"
    MISMATCH = "mismatch"
    UNVERIFIED = "unverified"  # low-confidence read - cannot be compared reliably
    MISSING = "missing"


class PhotoOutcome(StrEnum):
    LIKELY_MATCH = "likely_match"
    INCONCLUSIVE = "inconclusive"
    LIKELY_DIFFERENT = "likely_different"
    NO_FACE_DETECTED = "no_face_detected"
    MULTIPLE_FACES = "multiple_faces"
    POOR_QUALITY = "poor_quality"
    PROVIDER_UNAVAILABLE = "provider_unavailable"


class ReviewStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    CONFIRMED = "confirmed"  # reviewer agrees the images show the same person
    REJECTED = "rejected"  # reviewer does not accept the photo evidence


class ConsentPurpose(StrEnum):
    BIOMETRIC_PHOTO_VERIFICATION = "biometric_photo_verification"
    DOCUMENT_PROCESSING = "document_processing"


# ============================================================================ medical underwriting
class Gender(StrEnum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"
    UNDISCLOSED = "undisclosed"


class ApplicationStatus(StrEnum):
    REGISTERED = "registered"
    UNDER_ASSESSMENT = "under_assessment"
    ASSESSED = "assessed"
    UNDER_REVIEW = "under_review"
    DECIDED = "decided"
    WITHDRAWN = "withdrawn"


class MedicalAssessmentStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TestValidationStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNABLE_TO_VALIDATE = "UNABLE_TO_VALIDATE"


class TestFailureType(StrEnum):
    BELOW_REFERENCE_RANGE = "BELOW_REFERENCE_RANGE"
    ABOVE_REFERENCE_RANGE = "ABOVE_REFERENCE_RANGE"


class ApplicantIdentityOutcome(StrEnum):
    """Applicant identity verification outcome. Automated comparison only: never proof of identity and
    never verified with the issuing authority."""

    MATCH = "MATCH"  # every compared attribute agrees
    PARTIAL_MATCH = "PARTIAL_MATCH"  # agrees with acceptable variations (initials, spelling, low-confidence reads)
    MISMATCH = "MISMATCH"  # at least one confident, genuine discrepancy - for human review, never a rejection
    UNABLE_TO_VERIFY = "UNABLE_TO_VERIFY"  # required identity evidence is missing or unreadable
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"  # ambiguous evidence (day/month swap, age or address differences)


class DataQualityStatus(StrEnum):
    """Overall reliability of the medical evidence read for an assessment (not an eligibility outcome)."""

    ACCEPTABLE = "ACCEPTABLE"  # no issue of medium or high severity
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"  # at least one uncertain or incomplete item
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"  # no medical document or no readable medical information at all


class DataQualityIssueType(StrEnum):
    NO_MEDICAL_DOCUMENT = "NO_MEDICAL_DOCUMENT"
    NO_RESULTS_EXTRACTED = "NO_RESULTS_EXTRACTED"
    UNREADABLE_PAGE = "UNREADABLE_PAGE"
    LOW_OCR_CONFIDENCE_PAGE = "LOW_OCR_CONFIDENCE_PAGE"
    INCOMPLETE_REPORT = "INCOMPLETE_REPORT"
    REQUIRED_TEST_MISSING = "REQUIRED_TEST_MISSING"
    UNREADABLE_VALUE = "UNREADABLE_VALUE"
    LOW_CONFIDENCE_VALUE = "LOW_CONFIDENCE_VALUE"
    MISSING_VALUE = "MISSING_VALUE"
    INCOMPATIBLE_UNIT = "INCOMPATIBLE_UNIT"
    MISSING_REFERENCE = "MISSING_REFERENCE"
    NON_NUMERIC_RESULT = "NON_NUMERIC_RESULT"
    QUALITATIVE_REVIEW = "QUALITATIVE_REVIEW"


# Documents that carry medical test results / clinical findings.
MEDICAL_DOCUMENT_TYPES = {DocumentType.MEDICAL_EXAMINATION_REPORT, DocumentType.LAB_REPORT, DocumentType.ECG_REPORT,
                          DocumentType.MEDICAL_REPORT, DocumentType.DISCHARGE_SUMMARY}
