import type { ClaimStatus, FindingKind, IdentityStatus, InsuranceCategory, PhotoOutcome, Recommendation, ReviewStatus } from "@/types";
import { Car, Heart, Home, LifeBuoy, Plane, Shield, type LucideIcon } from "lucide-react";

export const CATEGORIES: { value: InsuranceCategory; label: string; icon: LucideIcon }[] = [
  { value: "health", label: "Health", icon: Heart },
  { value: "vehicle", label: "Vehicle", icon: Car },
  { value: "life", label: "Life", icon: LifeBuoy },
  { value: "travel", label: "Travel", icon: Plane },
  { value: "property", label: "Property", icon: Home },
  { value: "other", label: "Other", icon: Shield },
];

export const STATUS_LABEL: Record<ClaimStatus, string> = {
  draft: "Draft",
  submitted: "Submitted",
  under_verification: "Under Verification",
  ai_assessed: "AI Assessed",
  awaiting_documents: "Awaiting Documents",
  under_investigation: "Under Investigation",
  approved: "Approved",
  rejected: "Rejected",
  closed: "Closed",
};

export const RECOMMENDATION: Record<Recommendation, { label: string; tone: Tone; short: string }> = {
  recommended_for_approval: { label: "Recommended for Approval", short: "Approve", tone: "success" },
  recommended_for_rejection: { label: "Recommended for Rejection", short: "Reject", tone: "danger" },
  manual_investigation_required: { label: "Manual Investigation Required", short: "Investigate", tone: "warning" },
  additional_documents_required: { label: "Additional Documents Required", short: "More docs", tone: "info" },
};

export const FINDING_KIND: Record<FindingKind, { label: string; tone: Tone; description: string }> = {
  verified_fact: { label: "Verified facts", tone: "success", description: "Details confirmed across documents and policy records." },
  inconsistency: {
    label: "Inconsistencies",
    tone: "warning",
    description: "Confident reads that disagree. They need an explanation; they are not proof of wrongdoing.",
  },
  potential_fraud_indicator: {
    label: "Potential fraud indicators",
    tone: "danger",
    description: "Red flags that warrant review. Indicators alone never establish fraud.",
  },
  policy_violation: { label: "Policy conditions", tone: "danger", description: "Policy conditions that are not satisfied." },
  missing_information: { label: "Missing information", tone: "info", description: "Documents or details still required." },
  data_quality: {
    label: "Data quality",
    tone: "neutral",
    description: "Low-confidence reads or unreadable files. Check the original; these do not raise the risk score.",
  },
};

export type Tone = "success" | "danger" | "warning" | "info" | "neutral";

const IDENTITY_DOCS = ["aadhaar", "pan_card", "voter_id", "passport", "driving_license", "customer_photo"];
const withIdentity = (types: string[]) => [...types, ...IDENTITY_DOCS.filter((t) => !types.includes(t))];

export const DOCUMENT_TYPES_BY_CATEGORY: Record<InsuranceCategory, string[]> = {
  health: withIdentity(["claim_form", "hospital_bill", "discharge_summary", "medical_report", "prescription", "lab_report", "policy_document", "bank_details", "id_proof"]),
  vehicle: withIdentity(["claim_form", "vehicle_registration", "driving_license", "repair_estimate", "police_report", "damage_photo", "invoice", "policy_document", "id_proof"]),
  life: withIdentity(["claim_form", "death_certificate", "medical_cause_of_death", "policy_document", "nominee_proof", "police_report", "bank_details", "id_proof"]),
  travel: withIdentity(["claim_form", "passport", "travel_ticket", "travel_delay_proof", "hospital_bill", "police_report", "invoice", "policy_document", "id_proof"]),
  property: withIdentity(["claim_form", "property_ownership", "loss_assessment", "fire_brigade_report", "police_report", "invoice", "damage_photo", "policy_document", "id_proof"]),
  other: withIdentity(["claim_form", "invoice", "policy_document", "police_report", "bank_details", "id_proof", "other"]),
};

/* ---------------------------------------------------------------- identity & photo verification */
export const MATCH_LEVEL: Record<string, { label: string; tone: Tone; group: "match" | "variation" | "mismatch" | "unverified" | "missing" }> = {
  exact: { label: "Match", tone: "success", group: "match" },
  match: { label: "Match", tone: "success", group: "match" },
  valid_format: { label: "Well-formed", tone: "success", group: "match" },
  reordered: { label: "Match (order differs)", tone: "success", group: "match" },
  initials: { label: "Initials", tone: "info", group: "variation" },
  spelling_variant: { label: "Spelling variant", tone: "info", group: "variation" },
  partial: { label: "Partial name", tone: "info", group: "variation" },
  unverified: { label: "Unverified", tone: "neutral", group: "unverified" },
  mismatch: { label: "Mismatch", tone: "danger", group: "mismatch" },
  invalid_format: { label: "Invalid format", tone: "danger", group: "mismatch" },
  possible_format_swap: { label: "Day/month swap?", tone: "warning", group: "mismatch" },
  missing: { label: "Missing", tone: "warning", group: "missing" },
};

export const IDENTITY_STATUS: Record<IdentityStatus, { label: string; tone: Tone; description: string }> = {
  verified: { label: "Consistent", tone: "success", description: "Identity details agree across the documents and the reference record." },
  verified_with_variations: {
    label: "Consistent with variations",
    tone: "info",
    description: "Differences are explainable (initials, spelling variants, partial names) or could not be read reliably. Not treated as fraud.",
  },
  mismatch: { label: "Needs review", tone: "danger", description: "At least one identity attribute differs. A reviewer should look at the evidence." },
  insufficient: { label: "Insufficient", tone: "warning", description: "Required identity information is missing." },
};

export const PHOTO_OUTCOME: Record<PhotoOutcome, { label: string; tone: Tone; description: string }> = {
  likely_match: { label: "Similar faces", tone: "success", description: "Similarity is clearly above the configured threshold. This is resemblance, not proof of identity." },
  inconclusive: { label: "Inconclusive", tone: "warning", description: "Similarity is too close to the threshold to call. A person must compare the images." },
  likely_different: { label: "Low similarity", tone: "danger", description: "Similarity is clearly below the threshold. Age, image quality or pose can cause this; a person must review." },
  no_face_detected: { label: "No face found", tone: "neutral", description: "No usable face was detected in at least one image." },
  multiple_faces: { label: "Multiple faces", tone: "warning", description: "The customer photograph must show exactly one person." },
  poor_quality: { label: "Poor quality", tone: "warning", description: "A face was found but the image quality is too low to compare." },
  provider_unavailable: { label: "Not compared", tone: "neutral", description: "No face-comparison provider is available." },
};

export const REVIEW_STATUS: Record<ReviewStatus, { label: string; tone: Tone }> = {
  not_required: { label: "Review optional", tone: "neutral" },
  pending: { label: "Human review pending", tone: "warning" },
  confirmed: { label: "Reviewer: same person", tone: "success" },
  rejected: { label: "Reviewer: not confirmed", tone: "danger" },
};

/** Category-specific fields captured on the claim form (stored in claim.details). */
export const CATEGORY_FIELDS: Record<InsuranceCategory, { name: string; label: string; placeholder?: string }[]> = {
  health: [
    { name: "patient_name", label: "Patient name" },
    { name: "hospital_name", label: "Hospital" },
    { name: "diagnosis", label: "Diagnosis" },
  ],
  vehicle: [
    { name: "vehicle_registration", label: "Vehicle registration", placeholder: "KA05MN4321" },
    { name: "driver_name", label: "Driver name" },
    { name: "accident_location", label: "Accident location" },
  ],
  life: [
    { name: "life_assured", label: "Life assured" },
    { name: "cause_of_death", label: "Cause of death" },
    { name: "relationship", label: "Claimant relationship" },
  ],
  travel: [
    { name: "destination", label: "Destination" },
    { name: "cause_of_loss", label: "Type of loss", placeholder: "medical, baggage, delay…" },
    { name: "pnr", label: "PNR / booking ref" },
  ],
  property: [
    { name: "property_address", label: "Property address" },
    { name: "cause_of_loss", label: "Cause of loss", placeholder: "fire, flood, burglary…" },
  ],
  other: [{ name: "item", label: "Insured item" }],
};
