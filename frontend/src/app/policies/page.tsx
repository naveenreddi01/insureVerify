import { PageHeader } from "@/components/layout/app-shell";
import { PoliciesList } from "@/features/policies/policies-list";

export default function PoliciesPage() {
  return (
    <>
      <PageHeader title="Policies" description="Policies on record. Claims are checked against these policy terms." />
      <PoliciesList />
    </>
  );
}
