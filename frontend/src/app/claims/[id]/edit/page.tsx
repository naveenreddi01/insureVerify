"use client";

import { use } from "react";

import { PageHeader } from "@/components/layout/app-shell";
import { Skeleton } from "@/components/ui/primitives";
import { ClaimForm } from "@/features/claims/claim-form";
import { useClaim } from "@/hooks/use-claims";

export default function EditClaimPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data } = useClaim(id);
  return (
    <>
      <PageHeader title={data ? `Edit ${data.claim_number}` : "Edit claim"} description="Changing claim data makes the previous AI assessment stale — re-run verification afterwards." />
      {data ? <ClaimForm claim={data} /> : <Skeleton className="h-96" />}
    </>
  );
}
