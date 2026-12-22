import type {
  ApplicantIdentity,
  ApplicantIdentityItem,
  ApplicationDetail,
  ApplicationItem,
  ApplicationDocument,
  InsuranceProduct,
  MedicalAssessment,
  MedicalTestResult,
  ValidationSummary,
  DataQualityIssue,
  DataQualitySummary,
  Assessment,
  AuditEntry,
  ClaimDetail,
  ClaimDocument,
  ClaimListItem,
  Consent,
  CustomerDetail,
  CustomerListItem,
  Dashboard,
  IdentityVerification,
  PhotoVerification,
  Decision,
  Meta,
  Page,
  Policy,
  User,
} from "@/types";
import { authHeaders } from "./auth";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export class ApiError extends Error {
  constructor(public status: number, message: string, public body?: unknown) {
    super(message);
  }
}

function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => `${(e.loc ?? []).slice(1).join(".")}: ${e.msg}`).join("; ");
  }
  return fallback;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  for (const [k, v] of Object.entries(await authHeaders())) headers.set(k, v);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_URL}${path}`, { ...init, headers });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, errorMessage(body, res.statusText), body);
  return body as T;
}

function qs(params: Record<string, string | number | undefined | null>) {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") s.set(k, String(v));
  const str = s.toString();
  return str ? `?${str}` : "";
}

export interface ClaimFilters {
  q?: string;
  category?: string;
  status?: string;
  recommendation?: string;
  date_from?: string;
  date_to?: string;
  sort?: string;
  page?: number;
  page_size?: number;
}

export interface TestResultFilters {
  status?: string;
  failure_type?: string;
  code?: string;
  review_status?: string;
  section?: string;
  page?: number;
  page_size?: number;
}

export interface DataQualityIssueFilters {
  type?: string;
  severity?: string;
  review_status?: string;
  document_page?: number;
  page?: number;
  page_size?: number;
}

export const api = {
  me: () => request<User>("/me"),
  devUsers: () => request<User[]>("/dev/users"),
  meta: () => request<Meta>("/meta"),
  dashboard: () => request<Dashboard>("/dashboard"),
  policies: (q?: string, category?: string, customer_id?: string) =>
    request<Policy[]>(`/policies${qs({ q, category, customer_id })}`),
  createPolicy: (body: unknown) => request<Policy>("/policies", { method: "POST", body: JSON.stringify(body) }),

  // ---- applicants and medical assessments
  products: () => request<InsuranceProduct[]>("/insurance-products"),
  applicants: (q?: string, page = 1, status?: string) =>
    request<Page<ApplicationItem>>(`/applicants${qs({ q, page, status })}`),
  applicant: (id: string) => request<ApplicationDetail>(`/applicants/${id}`),
  registerApplicant: (body: unknown) =>
    request<ApplicationDetail>("/applicants", { method: "POST", body: JSON.stringify(body) }),
  uploadMedicalDocuments: (applicationId: string, files: File[], documentType = "medical_report") => {
    const fd = new FormData();
    fd.append("application_id", applicationId);
    fd.append("document_type", documentType);
    for (const f of files) fd.append("files", f);
    return request<ApplicationDocument[]>("/medical/documents/upload", { method: "POST", body: fd });
  },
  setApplicationDocumentType: (applicationId: string, docId: string, documentType: string) =>
    request<ApplicationDocument>(`/applicants/${applicationId}/documents/${docId}`, {
      method: "PATCH", body: JSON.stringify({ document_type: documentType }) }),
  deleteApplicationDocument: (applicationId: string, docId: string) =>
    request<void>(`/applicants/${applicationId}/documents/${docId}`, { method: "DELETE" }),
  runMedicalAssessment: (applicationId: string) =>
    request<MedicalAssessment>("/medical/assessments", { method: "POST", body: JSON.stringify({ application_id: applicationId }) }),
  medicalAssessment: (id: string) => request<MedicalAssessment>(`/medical/assessments/${id}`),
  testResults: (id: string, f: TestResultFilters = {}) =>
    request<Page<MedicalTestResult>>(`/medical/assessments/${id}/test-results${qs({ page_size: 500, ...f })}`),
  validationSummary: (id: string) => request<ValidationSummary>(`/medical/assessments/${id}/validation-summary`),
  runApplicantIdentity: (applicationId: string) =>
    request<ApplicantIdentity>(`/applicants/${applicationId}/identity-verifications`, { method: "POST" }),
  applicantIdentityHistory: (applicationId: string) =>
    request<ApplicantIdentityItem[]>(`/applicants/${applicationId}/identity-verifications`),
  latestApplicantIdentity: (applicationId: string) =>
    request<ApplicantIdentity | null>(`/applicants/${applicationId}/identity-verifications/latest`),
  applicantIdentity: (applicationId: string, verificationId: string) =>
    request<ApplicantIdentity>(`/applicants/${applicationId}/identity-verifications/${verificationId}`),
  dataQuality: (id: string) => request<DataQualitySummary>(`/medical/assessments/${id}/data-quality`),
  dataQualityIssues: (id: string, f: DataQualityIssueFilters = {}) =>
    request<Page<DataQualityIssue>>(`/medical/assessments/${id}/data-quality/issues${qs({ page_size: 500, ...f })}`),

  customers: (q?: string, page = 1) => request<Page<CustomerListItem>>(`/customers${qs({ q, page })}`),
  customer: (id: string) => request<CustomerDetail>(`/customers/${id}`),
  createCustomer: (body: unknown) => request<CustomerDetail>("/customers", { method: "POST", body: JSON.stringify(body) }),
  updateCustomer: (id: string, body: unknown) =>
    request<CustomerDetail>(`/customers/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  grantConsent: (id: string, body: unknown) =>
    request<Consent>(`/customers/${id}/consents`, { method: "POST", body: JSON.stringify(body) }),
  withdrawConsent: (id: string, consentId: string) =>
    request<Consent>(`/customers/${id}/consents/${consentId}/withdraw`, { method: "POST" }),

  claims: (f: ClaimFilters) => request<Page<ClaimListItem>>(`/claims${qs({ ...f })}`),
  claim: (id: string) => request<ClaimDetail>(`/claims/${id}`),
  createClaim: (body: unknown) => request<ClaimDetail>("/claims", { method: "POST", body: JSON.stringify(body) }),
  updateClaim: (id: string, body: unknown) =>
    request<ClaimDetail>(`/claims/${id}`, { method: "PATCH", body: JSON.stringify(body) }),

  uploadDocument: (id: string, file: File, documentType: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("document_type", documentType);
    return request<ClaimDocument>(`/claims/${id}/documents`, { method: "POST", body: fd });
  },
  deleteDocument: (id: string, docId: string) => request<void>(`/claims/${id}/documents/${docId}`, { method: "DELETE" }),
  reprocessDocument: (id: string, docId: string) =>
    request<ClaimDocument>(`/claims/${id}/documents/${docId}/reprocess`, { method: "POST" }),
  documentText: (id: string, docId: string) => request<{ text: string }>(`/claims/${id}/documents/${docId}/text`),
  documentBlob: async (id: string, docId: string) => {
    const res = await fetch(`${API_URL}/claims/${id}/documents/${docId}/content`, { headers: await authHeaders() });
    if (!res.ok) throw new ApiError(res.status, "Could not load document");
    return res.blob();
  },

  runAssessment: (id: string) => request<Assessment>(`/claims/${id}/assessments`, { method: "POST" }),
  assessments: (id: string) => request<Assessment[]>(`/claims/${id}/assessments`),
  decide: (id: string, body: unknown) => request<Decision>(`/claims/${id}/decisions`, { method: "POST", body: JSON.stringify(body) }),
  runIdentity: (id: string) => request<IdentityVerification>(`/claims/${id}/identity-verifications`, { method: "POST" }),
  latestIdentity: (id: string) => request<IdentityVerification | null>(`/claims/${id}/identity-verifications/latest`),
  runPhoto: (id: string, body: { reference_document_id?: string; photo_document_id?: string }) =>
    request<PhotoVerification>(`/claims/${id}/photo-verifications`, { method: "POST", body: JSON.stringify(body) }),
  photoVerifications: (id: string) => request<PhotoVerification[]>(`/claims/${id}/photo-verifications`),
  reviewPhoto: (id: string, pvId: string, body: { decision: "confirmed" | "rejected"; note: string }) =>
    request<PhotoVerification>(`/claims/${id}/photo-verifications/${pvId}/review`, { method: "POST", body: JSON.stringify(body) }),
  /** Face crop; only for users with biometric:view. Every fetch is audited server-side. */
  faceImage: async (id: string, pvId: string, which: "reference" | "photo") => {
    const res = await fetch(`${API_URL}/claims/${id}/photo-verifications/${pvId}/images/${which}`, {
      headers: await authHeaders(),
      cache: "no-store",
    });
    if (!res.ok) throw new ApiError(res.status, res.status === 410 ? "Image erased under the retention policy" : "Image not available");
    return res.blob();
  },
  claimAudit: (id: string) => request<AuditEntry[]>(`/claims/${id}/audit`),
  audit: (limit = 200) => request<AuditEntry[]>(`/audit${qs({ limit })}`),
};
