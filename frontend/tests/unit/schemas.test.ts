import { describe, expect, it } from "vitest";

import { claimFormSchema, decisionSchema, isOverride, toClaimPayload } from "@/lib/schemas";

const valid = {
  category: "health",
  policy_number: "HLT-2026-0001",
  claimant_name: "Priya Sharma",
  claimant_email: "",
  claimant_phone: "",
  incident_date: "2026-11-03",
  claim_amount: "84500",
  currency: "INR",
  description: "",
  details: { patient_name: "Priya Sharma", hospital_name: "  " },
} as const;

describe("claimFormSchema", () => {
  it("accepts a valid claim and drops blank details", () => {
    const parsed = claimFormSchema.parse(valid);
    expect(toClaimPayload(parsed)).toMatchObject({ claimant_email: null, details: { patient_name: "Priya Sharma" } });
  });
  it("rejects future dates, zero amounts and bad emails", () => {
    const r = claimFormSchema.safeParse({ ...valid, incident_date: "2999-01-01", claim_amount: "0", claimant_email: "x" });
    expect(r.success).toBe(false);
    const paths = r.error!.issues.map((i) => i.path[0]);
    expect(paths).toEqual(expect.arrayContaining(["incident_date", "claim_amount", "claimant_email"]));
  });
});

describe("decision rules", () => {
  it("requires a justification", () => {
    expect(decisionSchema.safeParse({ decision: "approve", reason: "ok", acknowledge_ai_override: false }).success).toBe(false);
  });
  it("detects overrides of the AI recommendation like the backend", () => {
    expect(isOverride("approve", "manual_investigation_required")).toBe(true);
    expect(isOverride("approve", "recommended_for_approval")).toBe(false);
    expect(isOverride("reject", "recommended_for_approval")).toBe(true);
    expect(isOverride("reject", "recommended_for_rejection")).toBe(false);
    expect(isOverride("refer_investigation", "recommended_for_approval")).toBe(false);
  });
});
