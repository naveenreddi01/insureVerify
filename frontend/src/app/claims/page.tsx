import { Suspense } from "react";

import { ClaimsList } from "@/features/claims/claims-list";

export default function ClaimsPage() {
  return (
    <Suspense>
      <ClaimsList />
    </Suspense>
  );
}
