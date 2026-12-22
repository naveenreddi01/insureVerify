import type { Tone } from "@/lib/constants";
import type {
  ApplicantIdentityOutcome,
  ApplicationStatus,
  IdentityComparisonRow,
  IdentitySource,
  DataQualityIssueType,
  DataQualityStatus,
  IssueSeverity,
  MedicalTestResult,
  TestValidationStatus,
} from "@/types";

/** Colours follow the spec: green PASS, red FAIL, amber UNABLE_TO_VALIDATE / review. */
export const VALIDATION_STATUS: Record<TestValidationStatus | "NOT_VALIDATED", { label: string; tone: Tone }> = {
  PASS: { label: "Pass", tone: "success" },
  FAIL: { label: "Fail", tone: "danger" },
  UNABLE_TO_VALIDATE: { label: "Unable to validate", tone: "warning" },
  NOT_VALIDATED: { label: "Not validated", tone: "neutral" },
};

export const FAILURE_TYPE: Record<string, string> = {
  BELOW_REFERENCE_RANGE: "Below range",
  ABOVE_REFERENCE_RANGE: "Above range",
};

/** Machine-readable causes produced by the backend validator. */
export const VALIDATION_CODE: Record<string, string> = {
  WITHIN_RANGE: "Within range",
  QUALITATIVE_MATCH: "Expected result",
  RANGE_RESULT_WITHIN: "Range within interval",
  BELOW_RANGE: "Below range",
  ABOVE_RANGE: "Above range",
  MISSING_VALUE: "Value missing",
  MISSING_REFERENCE: "No reference range",
  LOW_CONFIDENCE: "Low extraction confidence",
  UNIT_MISMATCH: "Unit mismatch",
  NON_NUMERIC: "Not comparable",
  QUALITATIVE_REVIEW: "Unexpected result",
  UNREADABLE_VALUE: "Unreadable value",
  UNUSABLE_REFERENCE: "Reference not interpretable",
};

/** Reliability of the evidence read; not an eligibility outcome. */
export const DATA_QUALITY_STATUS: Record<DataQualityStatus, { label: string; tone: Tone; hint: string }> = {
  ACCEPTABLE: { label: "Acceptable", tone: "success", hint: "No uncertain or incomplete evidence of medium or high severity." },
  MANUAL_REVIEW_REQUIRED: { label: "Manual review required", tone: "warning", hint: "Some evidence is uncertain or incomplete and must be checked against the original." },
  INSUFFICIENT_DATA: { label: "Insufficient data", tone: "danger", hint: "No readable medical information was found in the submitted documents." },
};

export const ISSUE_TYPE: Record<DataQualityIssueType, string> = {
  NO_MEDICAL_DOCUMENT: "No medical document",
  NO_RESULTS_EXTRACTED: "No results read",
  UNREADABLE_PAGE: "Unreadable page",
  LOW_OCR_CONFIDENCE_PAGE: "Low OCR confidence",
  INCOMPLETE_REPORT: "Incomplete report",
  REQUIRED_TEST_MISSING: "Required test missing",
  UNREADABLE_VALUE: "Unreadable value",
  LOW_CONFIDENCE_VALUE: "Low-confidence value",
  MISSING_VALUE: "Value missing",
  INCOMPATIBLE_UNIT: "Incompatible unit",
  MISSING_REFERENCE: "No usable reference range",
  NON_NUMERIC_RESULT: "Not comparable",
  QUALITATIVE_REVIEW: "Unexpected result",
};

export const SEVERITY: Record<IssueSeverity, { label: string; tone: Tone }> = {
  high: { label: "High", tone: "danger" },
  medium: { label: "Medium", tone: "warning" },
  low: { label: "Low", tone: "neutral" },
  info: { label: "Info", tone: "info" },
};

export const ISSUE_FILTERS: { key: string; label: string; params: Record<string, string> }[] = [
  { key: "all", label: "All issues", params: {} },
  { key: "high", label: "High", params: { severity: "high" } },
  { key: "medium", label: "Medium", params: { severity: "medium" } },
  { key: "low", label: "Low", params: { severity: "low" } },
];

/** Display names of the test codes the extractor knows (backend KNOWN_TESTS), plus ECG. */
const KNOWN_TEST_NAMES: Record<string, string> = {
  ecg: "ECG", creatinine: "Serum Creatinine", egfr: "eGFR", hba1c: "HbA1c", fasting_blood_sugar: "Fasting Blood Sugar",
  total_cholesterol: "Total Cholesterol", triglycerides: "Triglycerides", hdl: "HDL Cholesterol", ldl: "LDL Cholesterol",
  vldl: "VLDL Cholesterol", haemoglobin: "Haemoglobin",
};

/** "hdl" -> "HDL Cholesterol"; unknown codes: "urine_albumin" -> "Urine albumin". */
export function requirementLabel(code: string): string {
  if (KNOWN_TEST_NAMES[code]) return KNOWN_TEST_NAMES[code];
  const s = code.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export const APPLICATION_STATUS: Record<ApplicationStatus, { label: string; tone: Tone }> = {
  registered: { label: "Registered", tone: "neutral" },
  under_assessment: { label: "Under assessment", tone: "info" },
  assessed: { label: "Assessed", tone: "info" },
  under_review: { label: "Under review", tone: "warning" },
  decided: { label: "Decided", tone: "success" },
  withdrawn: { label: "Withdrawn", tone: "neutral" },
};

/** Filters offered on the results screen; each maps to API query parameters. */
export const RESULT_FILTERS: { key: string; label: string; params: Record<string, string> }[] = [
  { key: "all", label: "All", params: {} },
  { key: "pass", label: "Passed", params: { status: "PASS" } },
  { key: "fail", label: "Failed", params: { status: "FAIL" } },
  { key: "below", label: "Below range", params: { failure_type: "BELOW_REFERENCE_RANGE" } },
  { key: "above", label: "Above range", params: { failure_type: "ABOVE_REFERENCE_RANGE" } },
  { key: "unable", label: "Unable to validate", params: { status: "UNABLE_TO_VALIDATE" } },
  { key: "review", label: "Pending review", params: { review_status: "pending" } },
];

/** "1.200000" -> "1.2" (the API returns fixed-scale decimals). */
export function trimDecimal(v: string | null | undefined): string {
  if (v === null || v === undefined || v === "") return "";
  if (!/^-?\d+(\.\d+)?$/.test(v)) return v;
  return v.includes(".") ? v.replace(/0+$/, "").replace(/\.$/, "") : v;
}

/** Reference interval as a compact range, honouring exclusive bounds: "0.2–1.2", "< 200", "≥ 40". */
export function formatReferenceRange(r: Pick<MedicalTestResult,
  "reference_min" | "reference_max" | "reference_min_inclusive" | "reference_max_inclusive" | "reference_text">): string {
  const lo = trimDecimal(r.reference_min), hi = trimDecimal(r.reference_max);
  if (lo && hi) {
    if (r.reference_min_inclusive && r.reference_max_inclusive) return `${lo}–${hi}`;
    return `${r.reference_min_inclusive ? "≥" : ">"} ${lo} and ${r.reference_max_inclusive ? "≤" : "<"} ${hi}`;
  }
  if (hi) return `${r.reference_max_inclusive ? "≤" : "<"} ${hi}`;
  if (lo) return `${r.reference_min_inclusive ? "≥" : ">"} ${lo}`;
  return r.reference_text ?? "—";
}

/** Current value as printed on the report (unreadable values exactly as printed); "—" when the report has none. */
export function formatCurrentValue(r: Pick<MedicalTestResult, "value_text" | "value" | "result_type">): string {
  if (r.result_type === "missing") return "—";
  return r.value_text ?? trimDecimal(r.value) ?? "—";
}

/** Short reason for the table; the full text is shown on hover / expansion. */
export function shortReason(r: Pick<MedicalTestResult, "validation_status" | "validation_code" | "failure_type">): string {
  if (!r.validation_status) return "Not validated";
  if (r.validation_status === "FAIL" && r.failure_type) return FAILURE_TYPE[r.failure_type];
  return (r.validation_code && VALIDATION_CODE[r.validation_code]) || r.validation_status;
}

// ---------------------------------------------------------------- applicant identity verification
export const IDENTITY_OUTCOME: Record<ApplicantIdentityOutcome, { label: string; tone: Tone; hint: string }> = {
  MATCH: { label: "Match", tone: "success", hint: "Every compared attribute agrees with the applicant registration." },
  PARTIAL_MATCH: { label: "Partial match", tone: "info", hint: "Agrees with acceptable variations (initials, spelling) or some uncertain reads." },
  MISMATCH: { label: "Mismatch", tone: "danger", hint: "A confidently read value differs from the registration. For review - not a rejection." },
  MANUAL_REVIEW_REQUIRED: { label: "Manual review required", tone: "warning", hint: "Ambiguous evidence, such as a possible day/month swap or a differing printed age." },
  UNABLE_TO_VERIFY: { label: "Unable to verify", tone: "neutral", hint: "Required identity evidence is missing or unreadable." },
};

export const IDENTITY_SOURCES: { key: IdentitySource; label: string }[] = [
  { key: "identity_document", label: "Identity document" },
  { key: "medical_report", label: "Medical report" },
  { key: "lab_report", label: "Laboratory report" },
];

export const IDENTITY_SOURCE_LABEL: Record<string, string> = {
  registration: "Applicant registration", application: "Insurance application",
  identity_document: "Identity document", medical_report: "Medical report", lab_report: "Laboratory report",
};

export const MISSING_IDENTITY_ITEM: Record<string, string> = {
  identity_document: "Identity document",
  name_on_identity_document: "Name on identity document",
  name_on_medical_report: "Name on medical / laboratory report",
  medical_report: "Medical or laboratory report",
  date_of_birth: "Date of birth",
  gender: "Gender",
};

const ID_LABEL: Record<string, string> = {
  aadhaar_number: "Aadhaar", pan_number: "PAN", driving_license_number: "Driving licence",
  passport_number: "Passport", voter_id_number: "Voter ID", policy_holder: "Policy holder", declared_age: "Declared age",
};

/** Value as extracted (never corrected); identity numbers arrive masked or "withheld". */
export function identityValue(row: Pick<IdentityComparisonRow, "label" | "value">): string {
  if (row.value === null || row.value === undefined || row.value === "") return "—";
  const prefix = ID_LABEL[row.label] && !["policy_holder", "declared_age"].includes(row.label) ? `${ID_LABEL[row.label]} ` : "";
  return `${prefix}${row.value}`;
}

export function identityRowLabel(label: string): string | null {
  return ID_LABEL[label] ?? null;
}

/** "lab.pdf · p.4 · 85%" */
export function identityLocation(row: Pick<IdentityComparisonRow, "filename" | "page" | "confidence" | "source">): string {
  const parts = [row.filename ?? IDENTITY_SOURCE_LABEL[row.source] ?? row.source];
  if (row.page) parts.push(`p.${row.page}`);
  if (row.confidence !== null && row.confidence !== undefined && row.filename) parts.push(`${Math.round(row.confidence * 100)}% OCR`);
  return parts.join(" · ");
}

/** Document types an applicant file can be declared as (upload and later correction). */
export const APPLICANT_DOCUMENT_TYPES: { value: string; label: string }[] = [
  { value: "medical_report", label: "Medical report / pack" },
  { value: "medical_examination_report", label: "Medical examination report" },
  { value: "lab_report", label: "Laboratory report" },
  { value: "ecg_report", label: "ECG report" },
  { value: "aadhaar", label: "Aadhaar" },
  { value: "pan_card", label: "PAN card" },
  { value: "customer_photo", label: "Customer photograph" },
  { value: "other", label: "Other" },
];
