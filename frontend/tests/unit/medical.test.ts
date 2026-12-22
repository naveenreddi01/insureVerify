import { describe, expect, it } from "vitest";

import {
  APPLICANT_DOCUMENT_TYPES, formatCurrentValue, formatReferenceRange, RESULT_FILTERS, shortReason, trimDecimal,
  VALIDATION_STATUS,
} from "@/lib/medical";

const ref = (min: string | null, max: string | null, minInc = true, maxInc = true, text: string | null = null) => ({
  reference_min: min, reference_max: max, reference_min_inclusive: minInc, reference_max_inclusive: maxInc, reference_text: text,
});

describe("medical result formatting", () => {
  it("trims fixed-scale decimals from the API", () => {
    expect(trimDecimal("1.200000")).toBe("1.2");
    expect(trimDecimal("200.000000")).toBe("200");
    expect(trimDecimal("0.940000")).toBe("0.94");
    expect(trimDecimal(null)).toBe("");
  });

  it("formats reference ranges with inclusive and exclusive bounds", () => {
    expect(formatReferenceRange(ref("0.200000", "1.200000"))).toBe("0.2–1.2");
    expect(formatReferenceRange(ref(null, "200.000000", true, false))).toBe("< 200");
    expect(formatReferenceRange(ref(null, "200.000000"))).toBe("≤ 200");
    expect(formatReferenceRange(ref("40.000000", null, false))).toBe("> 40");
    expect(formatReferenceRange(ref(null, null, true, true, "Negative"))).toBe("Negative");
    expect(formatReferenceRange(ref(null, null))).toBe("—");
  });

  it("shows the printed value, and a dash when the report has none", () => {
    expect(formatCurrentValue({ value_text: "209.0", value: "209.000000", result_type: "numeric" })).toBe("209.0");
    expect(formatCurrentValue({ value_text: null, value: null, result_type: "missing" })).toBe("—");
    expect(formatCurrentValue({ value_text: "Non Reactive", value: null, result_type: "qualitative" })).toBe("Non Reactive");
  });

  it("summarises the reason per outcome", () => {
    expect(shortReason({ validation_status: "PASS", validation_code: "WITHIN_RANGE", failure_type: null })).toBe("Within range");
    expect(shortReason({ validation_status: "FAIL", validation_code: "BELOW_RANGE", failure_type: "BELOW_REFERENCE_RANGE" })).toBe("Below range");
    expect(shortReason({ validation_status: "UNABLE_TO_VALIDATE", validation_code: "UNIT_MISMATCH", failure_type: null })).toBe("Unit mismatch");
    expect(shortReason({ validation_status: null, validation_code: null, failure_type: null })).toBe("Not validated");
  });

  it("uses green, red and amber for PASS, FAIL and UNABLE_TO_VALIDATE", () => {
    expect([VALIDATION_STATUS.PASS.tone, VALIDATION_STATUS.FAIL.tone, VALIDATION_STATUS.UNABLE_TO_VALIDATE.tone])
      .toEqual(["success", "danger", "warning"]);
  });

  it("offers a filter for every status", () => {
    expect(RESULT_FILTERS.map((f) => f.key)).toEqual(["all", "pass", "fail", "below", "above", "unable", "review"]);
  });
});

describe("data-quality labels", () => {
  it("maps every data-quality status and issue type to a label", async () => {
    const { DATA_QUALITY_STATUS, ISSUE_TYPE, SEVERITY } = await import("@/lib/medical");
    expect(DATA_QUALITY_STATUS.ACCEPTABLE.tone).toBe("success");
    expect(DATA_QUALITY_STATUS.MANUAL_REVIEW_REQUIRED.tone).toBe("warning");
    expect(DATA_QUALITY_STATUS.INSUFFICIENT_DATA.tone).toBe("danger");
    expect(Object.keys(ISSUE_TYPE)).toHaveLength(13);
    expect(SEVERITY.high.tone).toBe("danger");
  });

  it("shows unreadable values exactly as printed and labels their cause", async () => {
    const { formatCurrentValue, shortReason } = await import("@/lib/medical");
    expect(formatCurrentValue({ value_text: "1O.4", value: null, result_type: "unreadable" })).toBe("1O.4");
    expect(shortReason({ validation_status: "UNABLE_TO_VALIDATE", validation_code: "UNREADABLE_VALUE", failure_type: null }))
      .toBe("Unreadable value");
  });

  it("labels configured requirement codes", async () => {
    const { requirementLabel, ISSUE_FILTERS } = await import("@/lib/medical");
    expect(requirementLabel("ecg")).toBe("ECG");
    expect(requirementLabel("hdl")).toBe("HDL Cholesterol");
    expect(requirementLabel("urine_albumin")).toBe("Urine albumin");
    expect(ISSUE_FILTERS.find((f) => f.key === "high")?.params).toEqual({ severity: "high" });
  });

  it("labels and colours applicant identity outcomes", async () => {
    const { IDENTITY_OUTCOME, IDENTITY_SOURCES, MISSING_IDENTITY_ITEM } = await import("@/lib/medical");
    expect(Object.keys(IDENTITY_OUTCOME).sort()).toEqual(["MANUAL_REVIEW_REQUIRED", "MATCH", "MISMATCH", "PARTIAL_MATCH", "UNABLE_TO_VERIFY"]);
    expect(IDENTITY_OUTCOME.MATCH.tone).toBe("success");
    expect(IDENTITY_OUTCOME.MISMATCH.tone).toBe("danger");
    expect(IDENTITY_OUTCOME.MANUAL_REVIEW_REQUIRED.tone).toBe("warning");
    expect(IDENTITY_OUTCOME.MISMATCH.hint).toMatch(/not a rejection/);
    expect(IDENTITY_SOURCES.map((s) => s.key)).toEqual(["identity_document", "medical_report", "lab_report"]);
    expect(MISSING_IDENTITY_ITEM.name_on_medical_report).toBe("Name on medical / laboratory report");
  });

  it("shows identity values as extracted, masked numbers with their type, and the source location", async () => {
    const { identityValue, identityLocation } = await import("@/lib/medical");
    expect(identityValue({ label: "patient_name", value: "Kavya Rao" })).toBe("Kavya Rao");
    expect(identityValue({ label: "pan_number", value: "XXXXX4417D" })).toBe("PAN XXXXX4417D");
    expect(identityValue({ label: "aadhaar_number", value: "withheld" })).toBe("Aadhaar withheld");
    expect(identityValue({ label: "gender", value: null })).toBe("—");
    expect(identityLocation({ filename: "pack.pdf", page: 4, confidence: 0.85, source: "lab_report" })).toBe("pack.pdf · p.4 · 85% OCR");
    expect(identityLocation({ filename: null, page: null, confidence: 1, source: "application" })).toBe("Insurance application");
  });
});

describe("applicant documents", () => {
  it("offers identity and medical document types for upload and correction", () => {
    const values = APPLICANT_DOCUMENT_TYPES.map((t) => t.value);
    expect(values).toContain("aadhaar");
    expect(values).toContain("lab_report");
  });
});
