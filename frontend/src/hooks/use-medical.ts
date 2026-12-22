"use client";

import * as React from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type DataQualityIssueFilters, type TestResultFilters } from "@/services/api";

export const medicalKeys = {
  products: ["insurance-products"] as const,
  applicants: (q: string, page: number) => ["applicants", q, page] as const,
  applicant: (id: string) => ["applicant", id] as const,
  assessment: (id: string) => ["medical-assessment", id] as const,
  results: (id: string, f: TestResultFilters) => ["medical-results", id, f] as const,
  qualityIssues: (id: string, f: DataQualityIssueFilters) => ["medical-quality-issues", id, f] as const,
  identity: (applicationId: string) => ["applicant-identity", applicationId] as const,
  identityHistory: (applicationId: string) => ["applicant-identity", applicationId, "history"] as const,
  identityVersion: (applicationId: string, vid: string | null) => ["applicant-identity", applicationId, "version", vid ?? "latest"] as const,
};

export function useProducts() {
  return useQuery({ queryKey: medicalKeys.products, queryFn: api.products, staleTime: 5 * 60_000 });
}

export function useApplicants(q: string, page = 1) {
  return useQuery({ queryKey: medicalKeys.applicants(q, page), queryFn: () => api.applicants(q, page), placeholderData: keepPreviousData });
}

/** Polls while any document is still being processed (OCR runs in the background). */
export function useApplicant(id: string) {
  return useQuery({
    queryKey: medicalKeys.applicant(id),
    queryFn: () => api.applicant(id),
    enabled: !!id,
    refetchInterval: (q) =>
      q.state.data?.documents.some((d) => d.status === "uploaded" || d.status === "processing") ? 2000 : false,
  });
}

export function useRegisterApplicant() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: unknown) => api.registerApplicant(body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["applicants"] }),
  });
}

export function useUploadMedicalDocuments(applicationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ files, documentType }: { files: File[]; documentType?: string }) =>
      api.uploadMedicalDocuments(applicationId, files, documentType),
    onSuccess: () => qc.invalidateQueries({ queryKey: medicalKeys.applicant(applicationId) }),
  });
}

/** Corrects the declared type of an uploaded file (e.g. Aadhaar) without re-uploading it. */
export function useSetApplicationDocumentType(applicationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ docId, documentType }: { docId: string; documentType: string }) =>
      api.setApplicationDocumentType(applicationId, docId, documentType),
    onSuccess: () => qc.invalidateQueries({ queryKey: medicalKeys.applicant(applicationId) }),
  });
}

/** Removes an uploaded file. Earlier assessment / verification versions are kept; re-run them to exclude it. */
export function useDeleteApplicationDocument(applicationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (docId: string) => api.deleteApplicationDocument(applicationId, docId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: medicalKeys.applicant(applicationId) });
      qc.invalidateQueries({ queryKey: medicalKeys.identity(applicationId) });
    },
  });
}

export function useRunMedicalAssessment(applicationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.runMedicalAssessment(applicationId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: medicalKeys.applicant(applicationId) });
      qc.invalidateQueries({ queryKey: ["applicants"] });
      qc.invalidateQueries({ queryKey: medicalKeys.identity(applicationId) }); // the assessment runs the identity stage
    },
  });
}

export function useApplicantIdentityHistory(applicationId: string, enabled = true) {
  return useQuery({ queryKey: medicalKeys.identityHistory(applicationId), queryFn: () => api.applicantIdentityHistory(applicationId), enabled });
}

/** A specific version, or the latest when ``verificationId`` is null. */
export function useApplicantIdentity(applicationId: string, verificationId: string | null, enabled = true) {
  return useQuery({
    queryKey: medicalKeys.identityVersion(applicationId, verificationId),
    queryFn: () => (verificationId ? api.applicantIdentity(applicationId, verificationId) : api.latestApplicantIdentity(applicationId)),
    enabled,
  });
}

export function useRunApplicantIdentity(applicationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.runApplicantIdentity(applicationId),
    onSuccess: () => qc.invalidateQueries({ queryKey: medicalKeys.identity(applicationId) }),
  });
}

export function useMedicalAssessment(id: string) {
  return useQuery({ queryKey: medicalKeys.assessment(id), queryFn: () => api.medicalAssessment(id) });
}

export function useTestResults(id: string, filters: TestResultFilters) {
  return useQuery({ queryKey: medicalKeys.results(id, filters), queryFn: () => api.testResults(id, filters), placeholderData: keepPreviousData });
}

export function useDataQualityIssues(id: string, filters: DataQualityIssueFilters) {
  return useQuery({ queryKey: medicalKeys.qualityIssues(id, filters), queryFn: () => api.dataQualityIssues(id, filters),
                    placeholderData: keepPreviousData });
}
