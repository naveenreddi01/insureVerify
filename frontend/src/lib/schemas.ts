import { z } from "zod";
import { parseWaitingMap, splitList, termFieldsFor } from "@/lib/policy-terms";

const today = () => new Date().toISOString().slice(0, 10);

export const claimFormSchema = z.object({
  category: z.enum(["health", "vehicle", "life", "travel", "property", "other"]),
  policy_number: z.string().trim().min(3, "Policy number is required").max(64),
  claimant_name: z.string().trim().min(2, "Claimant name is required").max(255),
  claimant_email: z.union([z.literal(""), z.email("Enter a valid email")]),
  claimant_phone: z
    .string()
    .trim()
    .max(32)
    .regex(/^[+\d\s()-]*$/, "Digits, spaces and + ( ) - only"),
  incident_date: z
    .string()
    .min(1, "Incident date is required")
    .refine((v) => v <= today(), "Incident date cannot be in the future"),
  claim_amount: z
    .string()
    .min(1, "Claim amount is required")
    .refine((v) => Number(v) > 0, "Claim amount must be greater than zero"),
  currency: z.string().length(3),
  description: z.string().max(5000),
  details: z.record(z.string(), z.string()),
});

export type ClaimFormValues = z.infer<typeof claimFormSchema>;

/** Convert form values to the API payload (drop empty optional fields). */
export function toClaimPayload(v: ClaimFormValues) {
  const details = Object.fromEntries(Object.entries(v.details).filter(([, val]) => val.trim() !== ""));
  return {
    ...v,
    claimant_email: v.claimant_email || null,
    claimant_phone: v.claimant_phone || null,
    details,
  };
}

export const decisionSchema = z
  .object({
    decision: z.enum(["approve", "reject", "request_documents", "refer_investigation"]),
    reason: z.string().trim().min(10, "Provide at least 10 characters of justification"),
    approved_amount: z.string().optional(),
    acknowledge_ai_override: z.boolean(),
  })
  .refine((v) => v.decision !== "approve" || !v.approved_amount || Number(v.approved_amount) >= 0, {
    path: ["approved_amount"],
    message: "Amount must be zero or more",
  });

export type DecisionValues = z.infer<typeof decisionSchema>;

/** Would the officer's decision contradict the AI recommendation? Mirrors backend logic. */
export function isOverride(decision: DecisionValues["decision"], recommendation?: string | null) {
  if (!recommendation) return false;
  if (decision === "approve") return recommendation !== "recommended_for_approval";
  if (decision === "reject") return recommendation === "recommended_for_approval";
  return false;
}

/* ---------------------------------------------------------------- Policy */
const money = (label: string, allowZero: boolean) =>
  z
    .string()
    .min(1, `${label} is required`)
    .refine((v) => !Number.isNaN(Number(v)) && (allowZero ? Number(v) >= 0 : Number(v) > 0),
      allowZero ? `${label} must be zero or more` : `${label} must be greater than zero`);

export const policyFormSchema = z
  .object({
    category: z.enum(["health", "vehicle", "life", "travel", "property", "other"]),
    policy_number: z
      .string()
      .trim()
      .min(3, "Policy number is required (3–64 characters)")
      .max(64)
      .regex(/^[A-Za-z0-9][A-Za-z0-9/-]*$/, "Letters, digits, - and / only"),
    product_name: z.string().trim().min(2, "Product name is required").max(255),
    customer_id: z.string(),
    holder_name: z.string().trim().min(2, "Policy holder name is required").max(255),
    holder_dob: z.string().refine((v) => !v || v < today(), "Date of birth must be in the past"),
    sum_insured: money("Sum insured", false),
    deductible: money("Deductible", true),
    currency: z.string().length(3),
    start_date: z.string().min(1, "Start date is required"),
    end_date: z.string().min(1, "End date is required"),
    is_active: z.boolean(),
    premium_paid: z.boolean(),
    terms: z.record(z.string(), z.string()),
  })
  .superRefine((v, ctx) => {
    if (v.start_date && v.end_date && v.end_date <= v.start_date) {
      ctx.addIssue({ code: "custom", path: ["end_date"], message: "End date must be after the start date" });
    }
    if (Number(v.deductible) >= Number(v.sum_insured)) {
      ctx.addIssue({ code: "custom", path: ["deductible"], message: "Deductible must be less than the sum insured" });
    }
    for (const f of termFieldsFor(v.category)) {
      const raw = (v.terms[f.key] ?? "").trim();
      if (!raw) continue;
      const path = ["terms", f.key];
      if ((f.kind === "days" || f.kind === "percent") && !/^\d+$/.test(raw)) {
        ctx.addIssue({ code: "custom", path, message: "Enter a whole number" });
      } else if (f.kind === "percent" && Number(raw) > 100) {
        ctx.addIssue({ code: "custom", path, message: "Must be between 0 and 100" });
      } else if (f.kind === "waiting_map") {
        const parsed = parseWaitingMap(raw);
        if ("error" in parsed) ctx.addIssue({ code: "custom", path, message: parsed.error });
      }
    }
    const ts = v.terms.trip_start, te = v.terms.trip_end;
    if (v.category === "travel" && ts && te && te < ts) {
      ctx.addIssue({ code: "custom", path: ["terms", "trip_end"], message: "Trip end must be on or after trip start" });
    }
  });

export type PolicyFormValues = z.infer<typeof policyFormSchema>;

/** Form values -> POST /policies payload. Only the terms that belong to the category are sent. */
export function toPolicyPayload(v: PolicyFormValues) {
  const terms: Record<string, unknown> = {};
  for (const f of termFieldsFor(v.category)) {
    const raw = (v.terms[f.key] ?? "").trim();
    if (!raw) continue;
    if (f.kind === "days" || f.kind === "percent") terms[f.key] = Number(raw);
    else if (f.kind === "list") terms[f.key] = splitList(raw);
    else if (f.kind === "waiting_map") {
      const parsed = parseWaitingMap(raw);
      if ("value" in parsed) terms[f.key] = parsed.value;
    } else terms[f.key] = raw;
  }
  return {
    category: v.category,
    policy_number: v.policy_number.trim().toUpperCase(),
    product_name: v.product_name.trim(),
    customer_id: v.customer_id || null,
    holder_name: v.holder_name.trim(),
    holder_dob: v.holder_dob || null,
    sum_insured: v.sum_insured,
    deductible: v.deductible || "0",
    currency: v.currency,
    start_date: v.start_date,
    end_date: v.end_date,
    is_active: v.is_active,
    premium_paid: v.premium_paid,
    terms,
  };
}
