"use client";

import { use } from "react";

import { ApplicantDetail } from "@/features/medical/applicant-detail";

export default function ApplicantPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ApplicantDetail id={id} />;
}
