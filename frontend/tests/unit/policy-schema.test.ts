import { describe, expect, it } from "vitest";

import { parseWaitingMap, splitList, termFieldsFor } from "@/lib/policy-terms";
import { policyFormSchema, toPolicyPayload, type PolicyFormValues } from "@/lib/schemas";

const base: PolicyFormValues = {
  category: "health", policy_number: "hlt-2026-0200", product_name: "CarePlus Individual", customer_id: "",
  holder_name: "Kavya Rao", holder_dob: "1985-09-03", sum_insured: "500000", deductible: "0", currency: "INR",
  start_date: "2026-01-01", end_date: "2026-12-31", is_active: true, premium_paid: true, terms: {},
};

const issues = (v: PolicyFormValues) => {
  const r = policyFormSchema.safeParse(v);
  return r.success ? {} : Object.fromEntries(r.error.issues.map((i) => [i.path.join("."), i.message]));
};

describe("policy form schema", () => {
  it("accepts a valid policy", () => {
    expect(policyFormSchema.safeParse(base).success).toBe(true);
  });

  it("rejects end date on or before start date", () => {
    expect(issues({ ...base, end_date: "2026-01-01" })).toHaveProperty("end_date");
  });

  it("rejects zero sum insured and a deductible not below the sum insured", () => {
    expect(issues({ ...base, sum_insured: "0" })).toHaveProperty("sum_insured");
    expect(issues({ ...base, deductible: "500000" })).toHaveProperty("deductible");
  });

  it("rejects bad policy numbers", () => {
    expect(issues({ ...base, policy_number: "ab" })).toHaveProperty("policy_number");
    expect(issues({ ...base, policy_number: "HLT 2026 01" })).toHaveProperty("policy_number");
  });

  it("validates term fields by kind", () => {
    expect(issues({ ...base, terms: { copay_percent: "120" } })).toHaveProperty("terms.copay_percent");
    expect(issues({ ...base, terms: { initial_waiting_days: "3.5" } })).toHaveProperty("terms.initial_waiting_days");
    expect(issues({ ...base, terms: { specific_waiting: "cataract 730" } })).toHaveProperty("terms.specific_waiting");
    expect(issues({ ...base, category: "travel", terms: { trip_start: "2026-05-10", trip_end: "2026-05-01" } }))
      .toHaveProperty("terms.trip_end");
  });

  it("ignores invalid terms that belong to another category", () => {
    expect(policyFormSchema.safeParse({ ...base, category: "vehicle", terms: { initial_waiting_days: "abc" } }).success).toBe(true);
  });
});

describe("toPolicyPayload", () => {
  it("normalises the number, converts terms and drops other categories' terms", () => {
    const p = toPolicyPayload({
      ...base,
      terms: {
        initial_waiting_days: "30", copay_percent: "10", exclusions: "cosmetic surgery, racing\nwar",
        specific_waiting: "Cataract: 730\nhernia : 365", insured_vehicle_registration: "KA 01 AB 1234", reporting_window_days: "",
      },
    });
    expect(p.policy_number).toBe("HLT-2026-0200");
    expect(p.customer_id).toBeNull();
    expect(p.terms).toEqual({
      initial_waiting_days: 30, copay_percent: 10, exclusions: ["cosmetic surgery", "racing", "war"],
      specific_waiting: { cataract: 730, hernia: 365 },
    });
  });

  it("only offers engine-supported keys per category", () => {
    expect(termFieldsFor("vehicle").map((f) => f.key)).toEqual(
      ["insured_vehicle_registration", "reporting_window_days", "copay_percent", "exclusions"]);
    expect(termFieldsFor("other").map((f) => f.key)).toEqual(["reporting_window_days", "copay_percent", "exclusions"]);
  });
});

describe("term helpers", () => {
  it("splits lists and parses waiting maps", () => {
    expect(splitList(" a, b \n\n c ")).toEqual(["a", "b", "c"]);
    expect(parseWaitingMap("x: 1")).toEqual({ value: { x: 1 } });
    expect(parseWaitingMap("x - 1")).toHaveProperty("error");
  });
});
