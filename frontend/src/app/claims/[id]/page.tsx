"use client";

import { use } from "react";

import { ClaimDetailView } from "@/features/claims/claim-detail";

export default function ClaimPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ClaimDetailView id={id} />;
}
