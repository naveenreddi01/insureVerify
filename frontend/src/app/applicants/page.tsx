import { PageHeader } from "@/components/layout/app-shell";
import { ApplicantsList } from "@/features/medical/applicants-list";

export default function ApplicantsPage() {
  return (
    <>
      <PageHeader title="Applicants" description="Applicants for insurance products, their medical documents and assessments." />
      <ApplicantsList />
    </>
  );
}
