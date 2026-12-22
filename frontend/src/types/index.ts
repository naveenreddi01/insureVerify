export type InsuranceCategory = "health" | "vehicle" | "life" | "travel" | "property" | "other";

export type ClaimStatus =
  | "draft"
  | "submitted"
  | "under_verification"
  | "ai_assessed"
  | "awaiting_documents"
  | "under_investigation"
  | "approved"
  | "rejected"
  | "closed";

export type Recommendation =
  | "recommended_for_approval"
  | "recommended_for_rejection"
  | "manual_investigation_required"
  | "additional_documents_required";

export type OfficerDecision = "approve" | "reject" | "request_documents" | "refer_investigation";
export type DocumentStatus = "uploaded" | "processing" | "processed" | "failed";
export type FindingKind =
  | "verified_fact"
  | "inconsistency"
  | "potential_fraud_indicator"
  | "policy_violation"
  | "missing_information"
  | "data_quality";
export type Severity = "info" | "low" | "medium" | "high";
export type UserRole = "admin" | "claims_officer" | "claims_analyst" | "fraud_investigator" | "auditor" | "viewer";

export interface User {
  id: string;
  email: string;
  display_name: string;
  role: UserRole;
  permissions?: string[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface Policy {
  id: string;
  customer_id: string | null;
  holder_dob?: string | null;
  policy_number: string;
  category: InsuranceCategory;
  product_name: string;
  holder_name: string;
  sum_insured: string;
  deductible: string;
  currency: string;
  start_date: string;
  end_date: string;
  is_active: boolean;
  premium_paid: boolean;
  terms: Record<string, unknown>;
}

export interface ClaimListItem {
  id: string;
  claim_number: string;
  category: InsuranceCategory;
  status: ClaimStatus;
  policy_number: string;
  claimant_name: string;
  incident_date: string;
  claim_amount: string;
  currency: string;
  latest_recommendation: Recommendation | null;
  risk_score: number | null;
  document_count: number;
  created_at: string;
  updated_at: string;
}

export interface ExtractedField {
  value: string;
  raw?: string;
  confidence: number;
  method: "pattern" | "key_value" | "llm";
  /** 1-based page the value was read from (null for form key/value pairs). */
  page?: number | null;
  /** Identity numbers (Aadhaar) are stored masked; the clear number is never kept. */
  masked?: boolean;
  checksum_valid?: boolean | null;
}

export interface ForensicSignal {
  code: string;
  title: string;
  detail: string;
  weight: number;
  caveat: string;
}

export interface ClaimDocument {
  id: string;
  claim_id: string;
  document_type: string;
  detected_type: string | null;
  classification_confidence: number | null;
  category_hint: InsuranceCategory | null;
  original_filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  status: DocumentStatus;
  page_count: number | null;
  ocr_provider: string | null;
  ocr_confidence: number | null;
  extracted_fields: Record<string, ExtractedField>;
  forensics: { analyzed?: boolean; signals?: ForensicSignal[]; tamper_risk?: number; ocr_warnings?: string[] };
  processing_error: string | null;
  created_at: string;
}

export interface Finding {
  id: string;
  kind: FindingKind;
  severity: Severity;
  code: string;
  title: string;
  detail: string;
  evidence: Record<string, unknown>;
  source: string;
}

export interface PolicyCheck {
  code: string;
  title: string;
  status: "pass" | "fail" | "warn" | "not_evaluable";
  detail: string;
  clause: string | null;
  rejection_ground: boolean;
}

export interface Assessment {
  id: string;
  claim_id: string;
  version: number;
  recommendation: Recommendation;
  confidence: number;
  risk_score: number;
  summary: string;
  rationale: string[];
  policy_checks: PolicyCheck[];
  required_documents: string[];
  recommended_payable_amount: string | null;
  llm_provider: string | null;
  llm_model: string | null;
  workflow_trace: { node: string; at: string; note: string }[];
  findings: Finding[];
  created_at: string;
}

export interface Decision {
  id: string;
  decision: OfficerDecision;
  approved_amount: string | null;
  reason: string;
  ai_recommendation: Recommendation | null;
  overrides_ai: boolean;
  decided_by: User;
  created_at: string;
}

export interface ClaimDetail extends ClaimListItem {
  claimant_email: string | null;
  claimant_phone: string | null;
  description: string;
  details: Record<string, string>;
  approved_amount: string | null;
  customer_id: string | null;
  customer: CustomerSummary | null;
  policy: Policy | null;
  documents: ClaimDocument[];
  latest_assessment: Assessment | null;
  decisions: Decision[];
  allowed_actions: ("edit" | "upload" | "assess" | "decide")[];
}

export interface AuditEntry {
  id: string;
  created_at: string;
  entity_type: string;
  entity_id: string;
  action: string;
  actor_name: string;
  data: Record<string, unknown>;
}

export interface Dashboard {
  kpis: {
    total_claims: number;
    pending_claims: number;
    documents_under_verification: number;
    recommended_for_approval: number;
    requiring_investigation: number;
    recommended_for_rejection: number;
    awaiting_documents: number;
    total_claim_amount: string;
    approved_amount: string;
  };
  monthly: { month: string; claims: number; amount: string; approved: number; rejected: number }[];
  categories: { category: InsuranceCategory; claims: number; amount: string }[];
  recent_activity: {
    id: string;
    created_at: string;
    action: string;
    entity_id: string;
    claim_number: string | null;
    actor_name: string;
    message: string;
  }[];
}

export interface Meta {
  categories: InsuranceCategory[];
  document_types: string[];
  required_documents: Record<InsuranceCategory, string[]>;
  llm: { provider: string; model: string };
  face_provider: {
    name: string | null;
    model: string | null;
    can_compare: boolean;
    threshold: number;
    inconclusive_margin: number;
    retention_days: number;
    consent_notice_version: string;
  };
}

/* ------------------------------------------------------------------ customers */
export interface CustomerSummary {
  id: string;
  customer_number: string;
  full_name: string;
  date_of_birth: string | null;
  biometric_consent: boolean;
}

export interface MaskedIdentifier {
  masked: string;
  format_valid: boolean;
  verification_level: "format_only";
}

export interface Consent {
  id: string;
  purpose: "biometric_photo_verification" | "document_processing";
  notice_version: string;
  method: string;
  granted_at: string;
  withdrawn_at: string | null;
  active: boolean;
}

export interface CustomerListItem {
  id: string;
  customer_number: string;
  full_name: string;
  date_of_birth: string | null;
  email: string | null;
  phone: string | null;
  city: string | null;
  created_at: string;
  policy_count: number;
  claim_count: number;
  biometric_consent: boolean;
}

export interface CustomerDetail extends CustomerListItem {
  address_line: string | null;
  state: string | null;
  postal_code: string | null;
  identifiers: Record<string, MaskedIdentifier>;
  consents: Consent[];
  policies: { id: string; policy_number: string; category: InsuranceCategory; product_name: string; start_date: string; end_date: string; is_active: boolean }[];
  claims: { id: string; claim_number: string; category: InsuranceCategory; status: ClaimStatus; claim_amount: string; incident_date: string }[];
}

/* ------------------------------------------------------------------ identity verification */
export type IdentityStatus = "verified" | "verified_with_variations" | "mismatch" | "insufficient";
export type MatchLevel =
  | "exact"
  | "reordered"
  | "initials"
  | "spelling_variant"
  | "partial"
  | "mismatch"
  | "unverified"
  | "missing"
  | "possible_format_swap"
  | "valid_format"
  | "invalid_format"
  | "match";

export interface IdentityRow {
  document_id: string | null;
  filename?: string | null;
  document_type: string;
  field: string;
  value: string | null;
  page?: number | null;
  confidence?: number | null;
  level: MatchLevel;
  against: string;
  against_value: string | null;
  explanation: string;
  score?: number;
  method?: string;
  pairwise?: boolean;
  matches_customer_record?: boolean | null;
  checks?: string[];
  verification_level?: "format_only";
}

export interface IdentityVerification {
  id: string;
  claim_id: string;
  version: number;
  status: IdentityStatus;
  summary: string;
  reference: { full_name: string; date_of_birth: string | null; source: string };
  name_comparisons: IdentityRow[];
  dob_comparisons: IdentityRow[];
  document_numbers: IdentityRow[];
  missing: { item: string; required: boolean; detail: string }[];
  created_at: string;
}

/* ------------------------------------------------------------------ photo verification */
export type PhotoOutcome =
  | "likely_match"
  | "inconclusive"
  | "likely_different"
  | "no_face_detected"
  | "multiple_faces"
  | "poor_quality"
  | "provider_unavailable";
export type ReviewStatus = "not_required" | "pending" | "confirmed" | "rejected";

export interface FaceSummary {
  faces_found: number;
  face: { box: number[]; detection_score: number; source: string } | null;
  quality: { face_width: number; face_height: number; sharpness: number; brightness: number; issues: string[]; usable: boolean } | null;
  note: string;
}

export interface PhotoVerification {
  id: string;
  claim_id: string;
  reference_document_id: string | null;
  photo_document_id: string | null;
  provider: string;
  provider_model: string | null;
  outcome: PhotoOutcome;
  similarity: number | null;
  threshold: number | null;
  inconclusive_margin: number | null;
  reference_face: FaceSummary;
  photo_face: FaceSummary;
  limitations: string[];
  review_status: ReviewStatus;
  review_note: string | null;
  reviewed_at: string | null;
  purge_after: string | null;
  purged_at: string | null;
  images_available: boolean;
  created_at: string;
}

/* ---------------------------------------------------------------- Medical verification (Phases 2-3) */
export type ApplicationStatus = "registered" | "under_assessment" | "assessed" | "under_review" | "decided" | "withdrawn";
export type MedicalAssessmentStatus = "running" | "completed" | "failed";
export type TestValidationStatus = "PASS" | "FAIL" | "UNABLE_TO_VALIDATE";
export type TestFailureType = "BELOW_REFERENCE_RANGE" | "ABOVE_REFERENCE_RANGE";
export type DataQualityStatus = "ACCEPTABLE" | "MANUAL_REVIEW_REQUIRED" | "INSUFFICIENT_DATA";
export type DataQualityIssueType =
  | "NO_MEDICAL_DOCUMENT" | "NO_RESULTS_EXTRACTED" | "UNREADABLE_PAGE" | "LOW_OCR_CONFIDENCE_PAGE" | "INCOMPLETE_REPORT"
  | "REQUIRED_TEST_MISSING" | "UNREADABLE_VALUE" | "LOW_CONFIDENCE_VALUE" | "MISSING_VALUE" | "INCOMPATIBLE_UNIT"
  | "MISSING_REFERENCE" | "NON_NUMERIC_RESULT" | "QUALITATIVE_REVIEW";
export type IssueSeverity = "info" | "low" | "medium" | "high";

export interface InsuranceProduct {
  id: string;
  code: string;
  name: string;
  category: InsuranceCategory;
  description: string;
  is_active: boolean;
  medical_requirements?: { version: number; required_tests: string[] | null; source: string } | null;
}

export interface AssessmentRef {
  id: string;
  version: number;
  status: MedicalAssessmentStatus;
  started_at: string;
  finished_at: string | null;
}

export interface ApplicationItem {
  id: string;
  reference: string;
  status: ApplicationStatus;
  customer: { id: string; customer_number: string; full_name: string; date_of_birth: string | null; gender: string | null };
  product: InsuranceProduct;
  policy_number: string | null;
  declared_age: number | null;
  claim_id: string | null;
  created_at: string;
  document_count: number;
  latest_assessment: AssessmentRef | null;
}

export interface PageMeta {
  page: number;
  source: string;
  confidence: number;
  detected_type: string | null;
  type_confidence: number | null;
}

export interface ApplicationDocument extends Omit<ClaimDocument, "claim_id"> {
  claim_id: string | null;
  application_id: string | null;
  page_meta: PageMeta[] | null;
}

export interface ApplicationDetail extends ApplicationItem {
  documents: ApplicationDocument[];
  assessments: AssessmentRef[];
}

export interface ValidationSummary {
  total: number;
  passed: number;
  failed: number;
  below_range: number;
  above_range: number;
  unable_to_validate: number;
  not_validated: number;
  pending_review: number;
  findings: number;
  by_code: Record<string, number>;
}

export interface MedicalAssessment extends AssessmentRef {
  application_id: string;
  input_fingerprint: string;
  stages: Record<string, { status: string; error?: string; [k: string]: unknown }>;
  extraction: {
    ecg?: { page: number; kind: "measurements" | "interpretation"; text?: string; parameters?: Record<string, string> }[];
    documents?: { document_id: string; pages: number; tests_found: number; unreadable_pages?: number[]; non_medical_pages?: number[] }[];
  };
  error: string | null;
  validation_summary: ValidationSummary | null;
  data_quality_status: DataQualityStatus | null;
  data_quality: DataQualitySummary | null;
  reused: boolean;
}

export interface DataQualityRequirements {
  configured: boolean;
  message?: string;
  version?: number;
  source?: string | null;
  required?: string[];
  present?: string[];
  present_without_value?: string[];
  missing?: string[];
}

export interface DataQualitySummary {
  status: DataQualityStatus | null;
  total_issues: number;
  high: number;
  medium: number;
  low: number;
  pending_review: number;
  by_type: Record<string, number>;
  min_ocr_confidence: number | null;
  requirements: DataQualityRequirements | null;
}

export interface DataQualityIssue {
  id: string;
  application_id: string;
  assessment_id: string;
  test_result_id: string | null;
  document_id: string | null;
  page: number | null;
  issue_type: DataQualityIssueType;
  severity: IssueSeverity;
  test_code: string | null;
  test_name: string | null;
  message: string;
  details: Record<string, unknown>;
  review_status: ReviewStatus;
  created_at: string;
  updated_at: string;
}

export interface MedicalTestResult {
  id: string;
  assessment_id: string;
  application_id: string;
  document_id: string | null;
  page: number | null;
  section: "lab" | "vital" | "derived";
  test_code: string;
  test_name: string;
  value_text: string | null;
  value: string | null;
  unit: string | null;
  result_type: "numeric" | "qualitative" | "range" | "bound" | "missing" | "unreadable";
  reference_text: string | null;
  reference_min: string | null;
  reference_max: string | null;
  reference_min_inclusive: boolean;
  reference_max_inclusive: boolean;
  reference_unit: string | null;
  source_line: string | null;
  extraction_confidence: number;
  notes: string[];
  validation_status: TestValidationStatus | null;
  failure_type: TestFailureType | null;
  validation_code: string | null;
  reason: string | null;
  failure_reason: string | null;
  review_status: ReviewStatus | null;
  validated_at: string | null;
}

// ---- applicant identity verification (Phase 5)
export type ApplicantIdentityOutcome = "MATCH" | "PARTIAL_MATCH" | "MISMATCH" | "UNABLE_TO_VERIFY" | "MANUAL_REVIEW_REQUIRED";
export type IdentitySource = "application" | "identity_document" | "medical_report" | "lab_report";

/** One value read from one source page, compared with the registration. */
export interface IdentityComparisonRow {
  source: IdentitySource | "registration";
  document_id: string | null;
  filename: string | null;
  page: number | null;
  label: string;
  value: string | number | null;
  raw: string | null;
  confidence: number | null;
  against: string | number | null;
  result: ApplicantIdentityOutcome | null;
  reason: string;
  match_level?: string;
  verification_level?: string;
  documents?: { document_id: string; page: number }[];
  field?: string;
}

export interface IdentityFieldResult {
  field: "name" | "date_of_birth" | "gender" | "age" | "address" | "id_number";
  label: string;
  registration: string | number | null;
  result: ApplicantIdentityOutcome | null;
  reason: string;
  sources: Record<IdentitySource, IdentityComparisonRow[]>;
}

export interface IdentityMissingItem {
  item: string;
  required: boolean;
  detail: string;
  pages?: { document_id: string; page: number }[];
}

export interface ApplicantIdentityItem {
  id: string;
  application_id: string;
  assessment_id: string | null;
  version: number;
  outcome: ApplicantIdentityOutcome;
  reason: string | null;
  review_status: string | null;
  discrepancy_count: number;
  missing_required: number;
  created_at: string;
}

export interface ApplicantIdentity extends ApplicantIdentityItem {
  status: string;
  summary: string;
  reference: Record<string, unknown>;
  field_results: IdentityFieldResult[];
  discrepancies: IdentityComparisonRow[];
  missing: IdentityMissingItem[];
  reused: boolean;
}
