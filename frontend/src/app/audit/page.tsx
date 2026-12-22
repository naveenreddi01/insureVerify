import { PageHeader } from "@/components/layout/app-shell";
import { GlobalAuditLog } from "@/features/claims/audit-timeline";

export default function AuditPage() {
  return (
    <>
      <PageHeader title="Audit log" description="Every claim change, AI assessment and officer decision, newest first." />
      <GlobalAuditLog />
    </>
  );
}
