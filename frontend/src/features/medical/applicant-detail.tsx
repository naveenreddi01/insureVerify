"use client";

import { Activity, FileUp, Loader2, Stethoscope, Trash2 } from "lucide-react";
import Link from "next/link";
import * as React from "react";
import { toast } from "sonner";

import {
  Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Dialog, DialogContent, DialogTrigger, EmptyState, Select,
  Skeleton, Table, Td, Th,
} from "@/components/ui/primitives";
import { PageHeader } from "@/components/layout/app-shell";
import { ApplicantIdentitySection } from "@/features/medical/applicant-identity";
import { useSession } from "@/features/auth/session";
import {
  useApplicant, useDeleteApplicationDocument, useRunMedicalAssessment, useSetApplicationDocumentType, useUploadMedicalDocuments,
} from "@/hooks/use-medical";
import { APPLICANT_DOCUMENT_TYPES, APPLICATION_STATUS } from "@/lib/medical";
import { formatDate, humanize } from "@/lib/utils";
import type { ApplicationDocument } from "@/types";

const DOC_TONE = { uploaded: "neutral", processing: "info", processed: "success", failed: "danger" } as const;

function pageSummary(d: ApplicationDocument): string {
  if (!d.page_meta?.length) return d.page_count ? `${d.page_count} page(s)` : "â€”";
  const noText = d.page_meta.filter((m) => m.source === "none").length;
  const types = [...new Set(d.page_meta.map((m) => m.detected_type).filter(Boolean))].map((t) => humanize(t as string));
  return `${d.page_meta.length} pages${types.length ? ` Â· ${types.join(", ")}` : ""}${noText ? ` Â· ${noText} without text` : ""}`;
}

function DocumentTypeCell({ applicationId, doc, editable }: { applicationId: string; doc: ApplicationDocument; editable: boolean }) {
  const set = useSetApplicationDocumentType(applicationId);
  const detected = doc.detected_type && doc.detected_type !== doc.document_type ? `detected: ${humanize(doc.detected_type)}` : null;
  if (!editable) {
    return <span className="text-xs">{humanize(doc.document_type ?? "—")}{detected && <span className="block text-muted-foreground">{detected}</span>}</span>;
  }
  const known = APPLICANT_DOCUMENT_TYPES.some((t) => t.value === doc.document_type);
  return (
    <div className="flex flex-col gap-0.5">
      <Select aria-label={`Type of ${doc.original_filename}`} className="h-7 w-auto text-xs" value={doc.document_type ?? ""}
              disabled={set.isPending} onChange={(e) => set.mutate({ docId: doc.id, documentType: e.target.value }, {
                onSuccess: () => toast.success("Document type updated"),
                onError: (err: Error) => toast.error(err.message),
              })}>
        {!known && doc.document_type && <option value={doc.document_type}>{humanize(doc.document_type)}</option>}
        {APPLICANT_DOCUMENT_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
      </Select>
      {detected && <span className="text-[11px] text-muted-foreground">{detected}</span>}
    </div>
  );
}

function DeleteDocumentButton({ applicationId, doc }: { applicationId: string; doc: ApplicationDocument }) {
  const [open, setOpen] = React.useState(false);
  const del = useDeleteApplicationDocument(applicationId);
  const busy = doc.status === "processing";
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="icon" variant="ghost" disabled={busy} aria-label={`Delete ${doc.original_filename}`}
                title={busy ? "Wait until processing has finished" : "Delete this document"}>
          <Trash2 className="text-danger" />
        </Button>
      </DialogTrigger>
      <DialogContent title="Delete document?"
                     description="The file is removed from this application. Earlier assessment and verification versions are kept as history; run them again to exclude this file.">
        <p className="truncate text-sm font-medium" title={doc.original_filename}>{doc.original_filename}</p>
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(doc.id, {
            onSuccess: () => { toast.success("Document deleted"); setOpen(false); },
            onError: (e: Error) => toast.error(e.message),
          })}><Trash2 />Delete</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function ApplicantDetail({ id }: { id: string }) {
  const { can } = useSession();
  const app = useApplicant(id);
  const upload = useUploadMedicalDocuments(id);
  const run = useRunMedicalAssessment(id);
  const fileInput = React.useRef<HTMLInputElement>(null);
  const [uploadType, setUploadType] = React.useState("medical_report");

  if (app.isLoading) return <Skeleton className="h-64" />;
  if (app.isError || !app.data) {
    return <Card><EmptyState title="Applicant not found">{(app.error as Error | null)?.message}</EmptyState></Card>;
  }
  const a = app.data;
  const processing = a.documents.some((d) => d.status === "uploaded" || d.status === "processing");
  const processed = a.documents.some((d) => d.status === "processed");
  const closed = a.status === "decided" || a.status === "withdrawn";

  const onFiles = (files: FileList | null) => {
    if (!files?.length) return;
    upload.mutate({ files: Array.from(files), documentType: uploadType }, {
      onSuccess: (docs) => toast.success(`${docs.length} file(s) uploaded; processing started`),
      onError: (e: Error) => toast.error(e.message),
    });
    if (fileInput.current) fileInput.current.value = "";
  };

  const runAssessment = () =>
    run.mutate(undefined, {
      onSuccess: (r) => toast.success(r.reused ? `These documents were already assessed (version ${r.version})`
        : r.status === "completed" ? `Assessment version ${r.version} completed` : `Assessment ${r.status}: ${r.error ?? ""}`),
      onError: (e: Error) => toast.error(e.message),
    });

  return (
    <>
      <PageHeader
        title={`${a.customer.full_name} Â· ${a.reference}`}
        description={<span className="inline-flex flex-wrap items-center gap-2">{a.product.name}
          <Badge tone={APPLICATION_STATUS[a.status].tone}>{APPLICATION_STATUS[a.status].label}</Badge></span>}
        actions={<Button variant="outline" asChild><Link href="/applicants">All applicants</Link></Button>}
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="flex flex-col gap-4 lg:col-span-2">
          <Card>
            <CardHeader className="flex-row items-start justify-between gap-4">
              <div>
                <CardTitle>Medical documents</CardTitle>
                <CardDescription>PDF, JPG or PNG. A combined medical pack is classified page by page.</CardDescription>
              </div>
              {can("document:upload") && !closed && (
                <div className="flex items-center gap-2">
                  <Select aria-label="Upload as" className="h-9 w-auto text-xs" value={uploadType} onChange={(e) => setUploadType(e.target.value)}>
                    {APPLICANT_DOCUMENT_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                  </Select>
                  <input ref={fileInput} type="file" multiple accept="application/pdf,image/jpeg,image/png" className="hidden"
                         onChange={(e) => onFiles(e.target.files)} aria-label="Choose medical documents" />
                  <Button variant="outline" onClick={() => fileInput.current?.click()} loading={upload.isPending}>
                    <FileUp />Upload
                  </Button>
                </div>
              )}
            </CardHeader>
            <CardContent className="p-0">
              {a.documents.length === 0 ? (
                <EmptyState icon={FileUp} title="No documents yet">Upload the medical examination report and laboratory results.</EmptyState>
              ) : (
                <Table>
                  <thead><tr><Th>File</Th><Th>Type</Th><Th>Status</Th><Th>Pages</Th><Th>Malware scan</Th><Th>Uploaded</Th>{can("document:upload") && !closed && <Th><span className="sr-only">Actions</span></Th>}</tr></thead>
                  <tbody>
                    {a.documents.map((d) => (
                      <tr key={d.id}>
                        <Td className="max-w-56 truncate" title={d.original_filename}>{d.original_filename}</Td>
                        <Td><DocumentTypeCell applicationId={a.id} doc={d} editable={can("document:upload") && !closed} /></Td>
                        <Td>
                          <Badge tone={DOC_TONE[d.status as keyof typeof DOC_TONE] ?? "neutral"}>
                            {(d.status === "processing" || d.status === "uploaded") && <Loader2 className="size-3 animate-spin" />}
                            {humanize(d.status)}
                          </Badge>
                        </Td>
                        <Td className="text-xs">{pageSummary(d)}</Td>
                        <Td className="text-xs">{humanize(String((d.forensics as { malware_scan?: { status?: string } })?.malware_scan?.status ?? "â€”"))}</Td>
                        <Td className="whitespace-nowrap text-xs">{formatDate(d.created_at, true)}</Td>
                        {can("document:upload") && !closed && (
                          <Td className="w-10 text-right"><DeleteDocumentButton applicationId={a.id} doc={d} /></Td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Medical assessments</CardTitle>
              <CardDescription>Extraction and reference-range validation of every test result.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {can("assessment:run") && !closed && (
                <Button onClick={runAssessment} loading={run.isPending} disabled={!processed || processing}>
                  <Activity />Run medical assessment
                </Button>
              )}
              {processing && <p className="text-xs text-muted-foreground">Waiting for document processing to finishâ€¦</p>}
              {a.assessments.length === 0 ? (
                <p className="text-sm text-muted-foreground">No assessment yet.</p>
              ) : (
                <ul className="flex flex-col divide-y rounded-md border text-sm">
                  {a.assessments.map((x) => (
                    <li key={x.id} className="flex items-center justify-between gap-2 px-3 py-2">
                      <span>Version {x.version} <span className="text-xs text-muted-foreground">Â· {formatDate(x.started_at, true)}</span></span>
                      <span className="flex items-center gap-2">
                        <Badge tone={x.status === "completed" ? "success" : x.status === "failed" ? "danger" : "info"}>{humanize(x.status)}</Badge>
                        {can("medical:read") && (
                          <Link className="text-primary hover:underline" href={`/medical/assessments/${x.id}`}>Results</Link>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {!can("medical:read") && a.assessments.length > 0 && (
                <p className="text-xs text-muted-foreground">Medical results are visible to underwriters and authorised officers only.</p>
              )}
            </CardContent>
          </Card>
          <div className="flex gap-2 rounded-lg border bg-info-soft p-4 text-xs leading-relaxed text-info">
            <Stethoscope className="mt-0.5 size-4 shrink-0" />
            Reference-range validation compares each value with the interval printed by the laboratory. It is not a
            diagnosis and does not decide eligibility; an authorised underwriter makes every decision.
          </div>
        </div>
      </div>
      <div className="mt-4">
        <ApplicantIdentitySection applicationId={a.id} canRun={processed && !closed} waiting={processing} />
      </div>
    </>
  );
}
