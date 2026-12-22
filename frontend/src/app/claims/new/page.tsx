import { PageHeader } from "@/components/layout/app-shell";
import { ClaimForm } from "@/features/claims/claim-form";
import type { InsuranceCategory } from "@/types";

const CATEGORY_VALUES = ["health", "vehicle", "life", "travel", "property", "other"];

export default async function NewClaimPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const policy = typeof sp.policy === "string" ? sp.policy.slice(0, 64) : undefined;
  const category = typeof sp.category === "string" && CATEGORY_VALUES.includes(sp.category) ? (sp.category as InsuranceCategory) : undefined;
  return (
    <>
      <PageHeader title="New claim" description="Register a claim, then attach documents for verification." />
      <ClaimForm prefill={{ policy_number: policy, category }} />
    </>
  );
}
