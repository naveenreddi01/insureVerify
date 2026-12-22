"use client";

import { AlertTriangle, FileSearch, IdCard, ShieldCheck } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, Select, Skeleton, Table, Td, Th } from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { useApplicantIdentity, useApplicantIdentityHistory, useRunApplicantIdentity } from "@/hooks/use-medical";
import {
  IDENTITY_OUTCOME, IDENTITY_SOURCE_LABEL, IDENTITY_SOURCES, identityLocation, identityRowLabel, identityValue, MISSING_IDENTITY_ITEM,
} from "@/lib/medical";
import { formatDate } from "@/lib/utils";
import type { ApplicantIdentity, IdentityComparisonRow, IdentityFieldResult } from "@/types";

function OutcomeBadge({ outcome, small }: { outcome: IdentityComparisonRow["result"]; small?: boolean }) {
  if (!outcome) return <Badge tone="neutral" className={small ? "px-1.5 py-0 text-[10px]" : undefined}>Info only</Badge>;
  const o = IDENTITY_OUTCOME[outcome];
  return <Badge tone={o.tone} className={small ? "px-1.5 py-0 text-[10px]" : undefined} title={o.hint}>{o.label}</Badge>;
}

/** Every value read for one field from one source: value as extracted, its result, document, page and OCR confidence. */
function SourceCell({ rows }: { rows: IdentityComparisonRow[] }) {
  if (!rows.length) return <span className="text-xs text-muted-foreground">Not printed</span>;
  return (
    <ul className="flex flex-col gap-1.5">
      {rows.map((r, i) => (
        <li key={i} title={r.reason} className="flex flex-col gap-0.5">
          <span className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium">{identityValue(r)}</span>
            <OutcomeBadge outcome={r.result} small />
          </span>
          <span className="text-[11px] text-muted-foreground">{identityLocation(r)}</span>
        </li>
      ))}
    </ul>
  );
}

function RegistrationCell({ f }: { f: IdentityFieldResult }) {
  const app = f.sources.application ?? [];
  return (
    <div className="flex flex-col gap-1">
      <span className="font-medium">{f.registration ?? <span className="font-normal text-muted-foreground">Not registered</span>}</span>
      {app.map((r, i) => (
        <span key={i} className="text-[11px] text-muted-foreground" title={r.reason}>
          {identityRowLabel(r.label) ?? "Application"}: {String(r.value)} <OutcomeBadge outcome={r.result} small />
        </span>
      ))}
    </div>
  );
}

function ComparisonTable({ v }: { v: ApplicantIdentity }) {
  return (
    <div className="overflow-x-auto">
      <Table className="text-sm">
        <thead>
          <tr>
            <Th>Field</Th><Th>Applicant registration</Th>
            {IDENTITY_SOURCES.map((s) => <Th key={s.key}>{s.label}</Th>)}
            <Th>Result</Th>
          </tr>
        </thead>
        <tbody>
          {v.field_results.map((f) => (
            <tr key={f.field} className="align-top">
              <Td className="font-medium">{f.label}</Td>
              <Td><RegistrationCell f={f} /></Td>
              {IDENTITY_SOURCES.map((s) => <Td key={s.key}><SourceCell rows={f.sources[s.key] ?? []} /></Td>)}
              <Td className="min-w-44">
                <div className="flex flex-col items-start gap-1">
                  {f.result ? <OutcomeBadge outcome={f.result} /> : <span className="text-xs text-muted-foreground">Not scored</span>}
                  <span className="text-[11px] leading-snug text-muted-foreground">{f.reason}</span>
                </div>
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
}

function Discrepancies({ v }: { v: ApplicantIdentity }) {
  if (!v.discrepancies.length) return null;
  return (
    <section className="flex flex-col gap-2">
      <h3 className="flex items-center gap-1.5 text-sm font-semibold"><AlertTriangle className="size-4 text-warning" />
        Discrepancies and uncertain reads ({v.discrepancies.length})</h3>
      <ul className="flex flex-col divide-y rounded-md border text-sm">
        {v.discrepancies.map((d, i) => {
          const field = v.field_results.find((f) => f.field === d.field)?.label ?? d.field;
          return (
            <li key={i} className="flex flex-col gap-1 px-3 py-2">
              <span className="flex flex-wrap items-center gap-2">
                <OutcomeBadge outcome={d.result} />
                <span className="font-medium">{field}</span>
                <span>{identityValue(d)}</span>
                <span className="text-xs text-muted-foreground">
                  {IDENTITY_SOURCE_LABEL[d.source] ?? d.source}
                  {d.filename ? ` · ${d.filename}` : ""}{d.page ? ` · page ${d.page}` : ""}
                  {d.documents?.length ? ` · pages ${d.documents.map((x) => x.page).join(", ")}` : ""}
                  {d.confidence !== null && d.filename ? ` · ${Math.round(d.confidence * 100)}% OCR` : ""}
                </span>
              </span>
              <span className="text-xs text-muted-foreground">{d.reason}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Missing({ v }: { v: ApplicantIdentity }) {
  if (!v.missing.length) return null;
  return (
    <section className="flex flex-col gap-2">
      <h3 className="flex items-center gap-1.5 text-sm font-semibold"><FileSearch className="size-4" />Missing information</h3>
      <ul className="flex flex-col divide-y rounded-md border text-sm">
        {v.missing.map((m) => (
          <li key={m.item} className="flex flex-col gap-1 px-3 py-2">
            <span className="flex items-center gap-2">
              <Badge tone={m.required ? "warning" : "neutral"}>{m.required ? "Required" : "Optional"}</Badge>
              <span className="font-medium">{MISSING_IDENTITY_ITEM[m.item] ?? m.item}</span>
            </span>
            <span className="text-xs text-muted-foreground">{m.detail}
              {m.pages?.length ? ` Unreadable page(s): ${m.pages.map((p) => p.page).join(", ")}.` : ""}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function ApplicantIdentitySection({ applicationId, canRun, waiting }: { applicationId: string; canRun: boolean; waiting: boolean }) {
  const { can } = useSession();
  const allowed = can("medical:read");
  const [selected, setSelected] = React.useState<string | null>(null);
  const history = useApplicantIdentityHistory(applicationId, allowed);
  const current = useApplicantIdentity(applicationId, selected, allowed);
  const run = useRunApplicantIdentity(applicationId);

  const onRun = () =>
    run.mutate(undefined, {
      onSuccess: (r) => {
        setSelected(null);
        toast.success(r.reused ? `Nothing changed since version ${r.version}; the existing result is shown`
          : `Identity verification version ${r.version}: ${IDENTITY_OUTCOME[r.outcome].label}`);
      },
      onError: (e: Error) => toast.error(e.message),
    });

  const v = current.data;
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-4">
        <div>
          <CardTitle className="flex items-center gap-2"><IdCard className="size-5" />Applicant identity verification</CardTitle>
          <CardDescription>Applicant registration compared with identity documents, medical and laboratory reports.</CardDescription>
        </div>
        {allowed && (
          <div className="flex items-center gap-2">
            {(history.data?.length ?? 0) > 1 && (
              <Select aria-label="Verification version" className="h-8 w-auto text-xs" value={selected ?? ""}
                      onChange={(e) => setSelected(e.target.value || null)}>
                <option value="">Latest (v{history.data![0].version})</option>
                {history.data!.slice(1).map((h) => (
                  <option key={h.id} value={h.id}>v{h.version} · {IDENTITY_OUTCOME[h.outcome].label} · {formatDate(h.created_at, true)}</option>
                ))}
              </Select>
            )}
            {canRun && can("assessment:run") && (
              <Button size="sm" variant="outline" onClick={onRun} loading={run.isPending} disabled={waiting}>
                <ShieldCheck />Verify identity
              </Button>
            )}
          </div>
        )}
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {!allowed ? (
          <p className="text-sm text-muted-foreground">Identity comparisons are visible to underwriters and authorised officers only.</p>
        ) : current.isLoading ? (
          <Skeleton className="h-40" />
        ) : current.isError ? (
          <p className="text-sm text-danger">{(current.error as Error).message}</p>
        ) : !v ? (
          <EmptyState icon={IdCard} title="Not verified yet">
            {waiting ? "Waiting for document processing to finish." : "Upload an identity document and the medical reports, then run the verification."}
          </EmptyState>
        ) : (
          <>
            <div className="flex flex-col gap-1.5 rounded-md border p-3">
              <span className="flex flex-wrap items-center gap-2 text-sm">
                <OutcomeBadge outcome={v.outcome} />
                <span className="text-muted-foreground">Version {v.version} · {formatDate(v.created_at, true)}
                  {v.review_status === "pending" ? " · pending reviewer confirmation" : ""}</span>
              </span>
              <p className="text-sm">{v.reason}</p>
              <p className="text-xs text-muted-foreground">{v.summary}</p>
            </div>
            <ComparisonTable v={v} />
            <Discrepancies v={v} />
            <Missing v={v} />
          </>
        )}
        <p className="text-[11px] leading-relaxed text-muted-foreground">
          Deterministic comparison on this server; nothing is sent to an external AI service. Identity numbers are shown
          masked and checked for format only, not with the issuing authority. A low-confidence read is never treated as a
          mismatch, and no result rejects an applicant: an authorised underwriter decides.
        </p>
      </CardContent>
    </Card>
  );
}
