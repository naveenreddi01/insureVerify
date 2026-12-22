"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as React from "react";
import { toast } from "sonner";

import { api } from "@/services/api";

export const verificationKeys = {
  identity: (claimId: string) => ["claim", claimId, "identity"] as const,
  photos: (claimId: string) => ["claim", claimId, "photos"] as const,
};

export function useLatestIdentity(claimId: string) {
  return useQuery({ queryKey: verificationKeys.identity(claimId), queryFn: () => api.latestIdentity(claimId) });
}

export function useRunIdentity(claimId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.runIdentity(claimId),
    onSuccess: (iv) => {
      qc.setQueryData(verificationKeys.identity(claimId), iv);
      qc.invalidateQueries({ queryKey: ["claim", claimId, "audit"] });
      toast.success("Identity validation completed");
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function usePhotoVerifications(claimId: string) {
  return useQuery({ queryKey: verificationKeys.photos(claimId), queryFn: () => api.photoVerifications(claimId) });
}

export function useRunPhoto(claimId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { reference_document_id?: string; photo_document_id?: string }) => api.runPhoto(claimId, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: verificationKeys.photos(claimId) });
      toast.success("Photo comparison completed — see the limitations before relying on it");
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useReviewPhoto(claimId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, decision, note }: { id: string; decision: "confirmed" | "rejected"; note: string }) =>
      api.reviewPhoto(claimId, id, { decision, note }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: verificationKeys.photos(claimId) });
      toast.success("Review recorded");
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

/**
 * Loads an authorised file (face crop or document) as an object URL. Deliberately not cached in
 * TanStack Query: biometric images live only while the component is mounted and are revoked after.
 */
export function useObjectUrl(key: string, load: () => Promise<Blob>, enabled = true) {
  const [state, setState] = React.useState<{ url?: string; type?: string; error?: string; loading: boolean }>({ loading: enabled });
  const loadRef = React.useRef(load);
  loadRef.current = load;
  React.useEffect(() => {
    if (!enabled) return;
    let url: string | undefined;
    let cancelled = false;
    setState({ loading: true });
    loadRef.current()
      .then((blob) => {
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setState({ url, type: blob.type, loading: false });
      })
      .catch((e: Error) => !cancelled && setState({ error: e.message, loading: false }));
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [key, enabled]);
  return state;
}
