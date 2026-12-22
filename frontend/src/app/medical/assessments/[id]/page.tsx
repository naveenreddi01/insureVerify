"use client";

import { use } from "react";

import { TestResultsView } from "@/features/medical/test-results-view";

export default function MedicalAssessmentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <TestResultsView id={id} />;
}
