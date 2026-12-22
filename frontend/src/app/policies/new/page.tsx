import { PageHeader } from "@/components/layout/app-shell";
import { PolicyForm } from "@/features/policies/policy-form";

export default function NewPolicyPage() {
  return (
    <>
      <PageHeader title="New policy" description="Create a policy, then register claims against it." />
      <PolicyForm />
    </>
  );
}
