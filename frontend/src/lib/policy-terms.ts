import type { InsuranceCategory } from "@/types";

/**
 * Policy `terms` keys understood by the backend policy engine (backend/app/policy_engine/engine.py).
 * Only these keys are offered, so a typo can't silently create a condition the engine ignores.
 */
export type TermKind = "days" | "percent" | "text" | "date" | "list" | "waiting_map";

export interface TermField {
  key: string;
  label: string;
  kind: TermKind;
  hint: string;
  placeholder?: string;
}

export const COMMON_TERMS: TermField[] = [
  { key: "reporting_window_days", label: "Reporting window (days)", kind: "days",
    hint: "The claim must be reported within this many days of the incident.", placeholder: "30" },
  { key: "copay_percent", label: "Co-pay (%)", kind: "percent",
    hint: "Share of the admissible amount borne by the insured (0–100).", placeholder: "10" },
  { key: "exclusions", label: "Exclusions", kind: "list",
    hint: "One per line or comma-separated, e.g. cosmetic surgery, racing.", placeholder: "cosmetic surgery\nself-inflicted injury" },
];

export const CATEGORY_TERMS: Record<InsuranceCategory, TermField[]> = {
  health: [
    { key: "initial_waiting_days", label: "Initial waiting period (days)", kind: "days",
      hint: "Illness claims within this period from the start date are not covered (accidents are).", placeholder: "30" },
    { key: "specific_waiting", label: "Condition-specific waiting periods", kind: "waiting_map",
      hint: "One per line as condition: days, e.g. cataract: 730.", placeholder: "cataract: 730\nhernia: 730" },
  ],
  vehicle: [
    { key: "insured_vehicle_registration", label: "Insured vehicle registration", kind: "text",
      hint: "Compared with the registration on the claim documents.", placeholder: "KA 05 MN 4321" },
  ],
  life: [
    { key: "suicide_exclusion_days", label: "Suicide exclusion (days)", kind: "days", hint: "Exclusion period from the start date.", placeholder: "365" },
    { key: "contestability_days", label: "Contestability period (days)", kind: "days",
      hint: "Claims within this period from the start date are flagged for closer review.", placeholder: "1095" },
    { key: "nominee_name", label: "Nominee name", kind: "text", hint: "Compared with the claimant." },
  ],
  travel: [
    { key: "trip_start", label: "Trip start", kind: "date", hint: "The incident must fall within the trip." },
    { key: "trip_end", label: "Trip end", kind: "date", hint: "" },
    { key: "covered_perils", label: "Covered perils", kind: "list", hint: "One per line or comma-separated.", placeholder: "baggage loss\nflight delay\nmedical emergency" },
  ],
  property: [
    { key: "insured_address", label: "Insured address", kind: "text", hint: "Compared with the loss location on the documents." },
    { key: "covered_perils", label: "Covered perils", kind: "list", hint: "One per line or comma-separated.", placeholder: "fire\nflood\nburglary" },
  ],
  other: [],
};

export function termFieldsFor(category: InsuranceCategory): TermField[] {
  return [...CATEGORY_TERMS[category], ...COMMON_TERMS];
}

export function splitList(raw: string): string[] {
  return raw.split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
}

/** "cataract: 730" lines -> {cataract: 730}. Returns the offending line on error. */
export function parseWaitingMap(raw: string): { value: Record<string, number> } | { error: string } {
  const value: Record<string, number> = {};
  for (const line of raw.split("\n").map((l) => l.trim()).filter(Boolean)) {
    const m = /^(.+?)\s*:\s*(\d+)$/.exec(line);
    if (!m) return { error: `Use "condition: days" — check "${line}"` };
    value[m[1].trim().toLowerCase()] = Number(m[2]);
  }
  return { value };
}

/** Policy number prefixes used by the seeded data, offered as a suggestion only. */
export const POLICY_PREFIX: Record<InsuranceCategory, string> = {
  health: "HLT", vehicle: "MOT", life: "LIF", travel: "TRV", property: "PRP", other: "OTH",
};
