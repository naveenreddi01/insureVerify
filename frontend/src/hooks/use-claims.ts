"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api, type ClaimFilters } from "@/services/api";

export const keys = {
  dashboard: ["dashboard"] as const,
  claims: (f: ClaimFilters) => ["claims", f] as const,
  claim: (id: string) => ["claim", id] as const,
  claimAudit: (id: string) => ["claim", id, "audit"] as const,
  assessments: (id: string) => ["claim", id, "assessments"] as const,
};

export function useDashboard() {
  return useQuery({ queryKey: keys.dashboard, queryFn: api.dashboard, refetchInterval: 30_000 });
}

export function useClaims(filters: ClaimFilters) {
  return useQuery({ queryKey: keys.claims(filters), queryFn: () => api.claims(filters), placeholderData: (prev) => prev });
}

export function useClaim(id: string) {
  return useQuery({
    queryKey: keys.claim(id),
    queryFn: () => api.claim(id),
    // Poll while any document is still being processed.
    refetchInterval: (q) =>
      q.state.data?.documents.some((d) => d.status === "uploaded" || d.status === "processing") ? 2000 : false,
  });
}

function useInvalidateClaim(id: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["claim", id] });
    qc.invalidateQueries({ queryKey: ["claims"] });
    qc.invalidateQueries({ queryKey: keys.dashboard });
  };
}

export function useUploadDocument(claimId: string) {
  const invalidate = useInvalidateClaim(claimId);
  return useMutation({
    mutationFn: ({ file, type }: { file: File; type: string }) => api.uploadDocument(claimId, file, type),
    onSuccess: (doc) => {
      toast.success(`${doc.original_filename} uploaded — processing started`);
      invalidate();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useDeleteDocument(claimId: string) {
  const invalidate = useInvalidateClaim(claimId);
  return useMutation({
    mutationFn: (docId: string) => api.deleteDocument(claimId, docId),
    onSuccess: () => {
      toast.success("Document removed");
      invalidate();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useReprocessDocument(claimId: string) {
  const invalidate = useInvalidateClaim(claimId);
  return useMutation({
    mutationFn: (docId: string) => api.reprocessDocument(claimId, docId),
    onSuccess: invalidate,
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useRunAssessment(claimId: string) {
  const invalidate = useInvalidateClaim(claimId);
  return useMutation({
    mutationFn: () => api.runAssessment(claimId),
    onSuccess: () => {
      toast.success("AI verification completed");
      invalidate();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useDecide(claimId: string) {
  const invalidate = useInvalidateClaim(claimId);
  return useMutation({
    mutationFn: (body: unknown) => api.decide(claimId, body),
    onSuccess: () => {
      toast.success("Decision recorded");
      invalidate();
    },
  });
}

export function useClaimAudit(claimId: string) {
  return useQuery({ queryKey: keys.claimAudit(claimId), queryFn: () => api.claimAudit(claimId) });
}
