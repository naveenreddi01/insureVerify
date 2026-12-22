"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api } from "@/services/api";

export const customerKeys = {
  list: (q: string, page: number) => ["customers", q, page] as const,
  detail: (id: string) => ["customer", id] as const,
  policies: (customerId?: string) => ["policies", customerId ?? "all"] as const,
};

export function useCustomers(q: string, page = 1) {
  return useQuery({ queryKey: customerKeys.list(q, page), queryFn: () => api.customers(q, page), placeholderData: (p) => p });
}

export function useCustomer(id: string | undefined) {
  return useQuery({ queryKey: customerKeys.detail(id ?? ""), queryFn: () => api.customer(id!), enabled: !!id });
}

export function usePolicies(customerId?: string) {
  return useQuery({ queryKey: customerKeys.policies(customerId), queryFn: () => api.policies(undefined, undefined, customerId) });
}

function useInvalidateCustomers() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["customers"] });
    qc.invalidateQueries({ queryKey: ["customer"] });
    qc.invalidateQueries({ queryKey: ["policies"] });
  };
}

export function useCreateCustomer() {
  const invalidate = useInvalidateCustomers();
  return useMutation({ mutationFn: (body: unknown) => api.createCustomer(body), onSuccess: invalidate });
}

export function useCreatePolicy() {
  const invalidate = useInvalidateCustomers();
  return useMutation({ mutationFn: (body: unknown) => api.createPolicy(body), onSuccess: invalidate });
}

export function useGrantConsent(customerId: string) {
  const invalidate = useInvalidateCustomers();
  return useMutation({
    mutationFn: (method: string) => api.grantConsent(customerId, { method, customer_informed: true }),
    onSuccess: () => {
      toast.success("Consent recorded");
      invalidate();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useWithdrawConsent(customerId: string) {
  const invalidate = useInvalidateCustomers();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (consentId: string) => api.withdrawConsent(customerId, consentId),
    onSuccess: () => {
      toast.success("Consent withdrawn — face images and customer photographs erased");
      invalidate();
      qc.invalidateQueries({ queryKey: ["claim"] });
    },
    onError: (e: Error) => toast.error(e.message),
  });
}
