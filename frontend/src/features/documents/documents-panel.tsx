"use client";

import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Circle,
  ExternalLink,
  FileText,
  Loader2,
  RefreshCw,
  Trash2,
  UploadCloud,
  XCircle,
} from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, Label, Select } from "@/components/ui/primitives";
import { useDeleteDocument, useReprocessDocument, useUploadDocument } from "@/hooks/use-claims";
import { DOCUMENT_TYPES_BY_CATEGORY } from "@/lib/constants";
import { cn, formatBytes, formatDate, humanize, percent } from "@/lib/utils";
import { api } from "@/services/api";
import type { ClaimDetail, ClaimDocument } from "@/types";

const ACCEPT = "application/pdf,image/jpeg,image/png,image/tiff,text/plain";

export function RequiredDocuments({ claim, required }: { claim: ClaimDetail; required: string[] }) {
  const present = new Set(claim.documents.flatMap((d) => [d.document_type, d.detected_type ?? ""]));
  const extra = claim.latest_assessment?.required_documents.filter((d) => !required.includes(d)) ?? [];
  const all = [...required, ...extra];
  return (
    <ul className="space-y-1.5 text-sm">
      {all.map((t) => (
        <li key={t} className="flex items-center gap-2">
          {present.has(t) ? <CheckCircle2 className="size-4 text-success" aria-label="Provided" /> : <Circle className="size-4 text-muted-foreground" aria-label="Missing" />}
          <span className={present.has(t) ? "" : "text-muted-foreground"}>{humanize(t)}</span>
          {extra.includes(t) && <Badge tone="info">conditional</Badge>}
        </li>
      ))}
    </ul>
  );
}

function UploadBox({ claim }: { claim: ClaimDetail }) {
  const types = DOCUMENT_TYPES_BY_CATEGORY[claim.category];
  const [docType, setDocType] = React.useState(types[0]);
  const [drag, setDrag] = React.useState(false);
  const inputRef = React.useRef<HTMLInputElement>(null);
  const upload = useUploadDocument(claim.id);

  const send = (files: FileList | null) => {
    if (!files) return;
    for (const file of Array.from(files)) {
      if (file.size > 25 * 1024 * 1024) {
        toast.error(`${file.name} exceeds 25 MB`);
        continue;
      }
      upload.mutate({ file, type: docType });
    }
    if (inputRef.current) inputRef.current.value = "";
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="doc-type">Document type</Label>
        <Select id="doc-type" value={docType} onChange={(e) => setDocType(e.target.value)}>
          {types.map((t) => (
            <option key={t} value={t}>{humanize(t)}</option>
          ))}
        </Select>
      </div>
      <button
        type="button"
        onClick={() => inputRef.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); send(e.dataTransfer.files); }}
        className={cn(
          "flex w-full flex-col items-center gap-1.5 rounded-lg border-2 border-dashed p-6 text-center transition",
          drag ? "border-primary bg-accent" : "border-input hover:bg-muted",
        )}
      >
        {upload.isPending ? <Loader2 className="size-6 animate-spin text-primary" /> : <UploadCloud className="size-6 text-muted-foreground" />}
        <span className="text-sm font-medium">Drop files or click to upload</span>
        <span className="text-xs text-muted-foreground">PDF, JPEG, PNG or TIFF · up to 25 MB</span>
      </button>
      <input ref={inputRef} type="file" accept={ACCEPT} multiple className="hidden" onChange={(e) => send(e.target.files)} />
    </div>
  );
}

function DocStatus({ doc }: { doc: ClaimDocument }) {
  if (doc.status === "processed") return <Badge tone="success"><CheckCircle2 className="size-3" />Processed</Badge>;
  if (doc.status === "failed") return <Badge tone="danger"><XCircle className="size-3" />Failed</Badge>;
  return <Badge tone="info"><Loader2 className="size-3 animate-spin" />{humanize(doc.status)}</Badge>;
}

function DocumentRow({ claim, doc, canEdit }: { claim: ClaimDetail; doc: ClaimDocument; canEdit: boolean }) {
  const [open, setOpen] = React.useState(false);
  const del = useDeleteDocument(claim.id);
  const reprocess = useReprocessDocument(claim.id);
  const signals = doc.forensics.signals ?? [];
  const fields = Object.entries(doc.extracted_fields);
  const lowConf = doc.ocr_confidence !== null && doc.ocr_confidence < 0.55;

  const view = async () => {
    try {
      const blob = await api.documentBlob(claim.id, doc.id);
      window.open(URL.createObjectURL(blob), "_blank", "noopener");
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  return (
    <li className="py-3">
      <div className="flex flex-wrap items-center gap-3">
        <FileText className="size-5 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium">{doc.original_filename}</p>
          <p className="text-xs text-muted-foreground">
            {humanize(doc.document_type)} · {formatBytes(doc.size_bytes)}
            {doc.page_count ? ` · ${doc.page_count} page${doc.page_count > 1 ? "s" : ""}` : ""} · {formatDate(doc.created_at, true)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <DocStatus doc={doc} />
          {doc.status === "processed" && (
            <Badge tone={lowConf ? "warning" : "neutral"} title={`Reading confidence via ${doc.ocr_provider}`}>
              OCR {percent(doc.ocr_confidence)}
            </Badge>
          )}
          {doc.detected_type && doc.detected_type !== doc.document_type && (
            <Badge tone="warning" title="Content resembles a different document type">Looks like {humanize(doc.detected_type)}</Badge>
          )}
          {signals.length > 0 && (
            <Badge tone="warning"><AlertTriangle className="size-3" />{signals.length} forensic signal{signals.length > 1 ? "s" : ""}</Badge>
          )}
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" onClick={view} aria-label="Open document"><ExternalLink /></Button>
          {canEdit && (
            <>
              <Button variant="ghost" size="icon" aria-label="Re-run processing" onClick={() => reprocess.mutate(doc.id)} disabled={reprocess.isPending}>
                <RefreshCw />
              </Button>
              <Button variant="ghost" size="icon" aria-label="Delete document"
                      onClick={() => confirm(`Remove ${doc.original_filename}?`) && del.mutate(doc.id)}>
                <Trash2 />
              </Button>
            </>
          )}
          <Button variant="ghost" size="icon" onClick={() => setOpen(!open)} aria-expanded={open} aria-label="Show extracted data">
            <ChevronDown className={cn("transition", open && "rotate-180")} />
          </Button>
        </div>
      </div>

      {open && (
        <div className="mt-3 grid gap-4 rounded-md bg-muted/60 p-4 md:grid-cols-2">
          <div>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Extracted fields</p>
            {fields.length === 0 ? (
              <p className="text-xs text-muted-foreground">{doc.processing_error ?? "No fields recognised."}</p>
            ) : (
              <table className="w-full text-xs">
                <tbody>
                  {fields.map(([k, f]) => (
                    <tr key={k} className="border-b border-border/60 last:border-0" title={f.raw}>
                      <td className="py-1 pr-2 text-muted-foreground">{humanize(k)}</td>
                      <td className="py-1 pr-2 font-medium">{f.value}</td>
                      <td className="py-1 text-right">
                        <span className={cn("tabular", f.confidence < 0.55 ? "text-warning" : "text-muted-foreground")}>{percent(f.confidence)}</span>
                        {f.method === "llm" && <Badge className="ml-1" tone="info">AI</Badge>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Document forensics</p>
            {signals.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                {doc.forensics.analyzed === false ? "Could not be analysed." : "No manipulation signals detected."}
              </p>
            ) : (
              <ul className="space-y-2">
                {signals.map((s) => (
                  <li key={s.code} className="text-xs">
                    <p className="font-medium">{s.title}</p>
                    <p className="text-muted-foreground">{s.detail}</p>
                    <p className="mt-0.5 italic text-muted-foreground">Caveat: {s.caveat}</p>
                  </li>
                ))}
              </ul>
            )}
            {(doc.forensics.ocr_warnings ?? []).map((w) => (
              <p key={w} className="mt-2 text-xs text-warning">{w}</p>
            ))}
          </div>
        </div>
      )}
    </li>
  );
}

export function DocumentsPanel({ claim, required }: { claim: ClaimDetail; required: string[] }) {
  const canUpload = claim.allowed_actions.includes("upload");
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader>
          <CardTitle>Documents ({claim.documents.length})</CardTitle>
          <CardDescription>Each file is read (OCR), classified, field-extracted and checked for signs of editing.</CardDescription>
        </CardHeader>
        <CardContent>
          {claim.documents.length === 0 ? (
            <EmptyState icon={FileText} title="No documents yet">Upload the documents listed under “Required documents”.</EmptyState>
          ) : (
            <ul className="divide-y">
              {claim.documents.map((d) => <DocumentRow key={d.id} claim={claim} doc={d} canEdit={canUpload} />)}
            </ul>
          )}
        </CardContent>
      </Card>
      <div className="flex flex-col gap-4">
        {canUpload && (
          <Card>
            <CardHeader><CardTitle>Upload</CardTitle></CardHeader>
            <CardContent><UploadBox claim={claim} /></CardContent>
          </Card>
        )}
        <Card>
          <CardHeader><CardTitle>Required documents</CardTitle></CardHeader>
          <CardContent><RequiredDocuments claim={claim} required={required} /></CardContent>
        </Card>
      </div>
    </div>
  );
}
