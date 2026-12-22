"use client";

import { AlertTriangle, ChevronDown, ChevronRight, HeartPulse, Lock, Stethoscope } from "lucide-react";
import Link from "next/link";
import * as React from "react";

import { PageHeader } from "@/components/layout/app-shell";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, EmptyState, Skeleton, Table, Td, Th } from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { DataQualityPanel } from "@/features/medical/data-quality-panel";
import { useApplicant, useMedicalAssessment, useTestResults } from "@/hooks/use-medical";
import { DATA_QUALITY_STATUS, formatCurrentValue, formatReferenceRange, RESULT_FILTERS, shortReason, VALIDATION_STATUS } from "@/lib/medical";
import { cn, formatDate } from "@/lib/utils";
import type { MedicalTestResult, ValidationSummary } from "@/types";

function SummaryCards({ s, active, onPick }: { s: ValidationSummary; active: string; onPick: (k: string) => void }) {
  const cards = [
    { key: "all", label: "Total tests", value: s.total, sub: null, tone: "" },
    { key: "pass", label: "Passed", value: s.passed, sub: null, tone: "text-success" },
    { key: "fail", label: "Failed", value: s.failed, sub: `${s.below_range} below · ${s.above_range} above`, tone: "text-danger" },
    { key: "unable", label: "Unable to validate", value: s.unable_to_validate, sub: null, tone: "text-warning" },
    { key: "review", label: "Pending review", value: s.pending_review, sub: null, tone: "text-warning" },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
      {cards.map((c) => (
        <button key={c.key} type="button" onClick={() => onPick(c.key)} aria-pressed={active === c.key}
                className={cn("rounded-lg border bg-card p-4 text-left shadow-sm transition hover:border-primary/40",
                  active === c.key && "border-primary ring-1 ring-primary/30")}>
          <p className="text-xs text-muted-foreground">{c.label}</p>
          <p className={cn("tabular mt-1 text-2xl font-semibold", c.tone)}>{c.value}</p>
          {c.sub && <p className="mt-0.5 text-[11px] text-muted-foreground">{c.sub}</p>}
        </button>
      ))}
    </div>
  );
}

function ResultRow({ r, docName }: { r: MedicalTestResult; docName: string }) {
  const [open, setOpen] = React.useState(false);
  const st = VALIDATION_STATUS[r.validation_status ?? "NOT_VALIDATED"];
  const rowTone = r.validation_status === "FAIL" ? "bg-danger-soft/40" : r.validation_status === "UNABLE_TO_VALIDATE" ? "bg-warning-soft/30" : "";
  return (
    <>
      <tr className={cn("align-top", rowTone)}>
        <Td className="w-8 pr-0">
          <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={`Details for ${r.test_name}`}
                  className="rounded p-0.5 text-muted-foreground hover:bg-muted">
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        </Td>
        <Td className="min-w-48 font-medium">
          {r.test_name}
          {r.section !== "lab" && <span className="ml-1 text-xs font-normal text-muted-foreground">({r.section})</span>}
        </Td>
        <Td className="tabular text-right">
          {r.result_type === "unreadable" ? (
            <span className="font-mono text-warning" title="Printed value could not be read; shown exactly as printed">{formatCurrentValue(r)} ?</span>
          ) : formatCurrentValue(r)}
        </Td>
        <Td className="tabular whitespace-nowrap">{formatReferenceRange(r)}</Td>
        <Td className="whitespace-nowrap">{r.unit ?? (r.reference_unit ? <span className="text-muted-foreground">{r.reference_unit}</span> : "—")}</Td>
        <Td><Badge tone={st.tone}>{st.label}</Badge></Td>
        <Td className="min-w-56">
          <p className="text-sm">{shortReason(r)}</p>
          {r.validation_status !== "PASS" && r.reason && <p className="mt-0.5 text-xs text-muted-foreground">{r.reason}</p>}
        </Td>
        <Td className="whitespace-nowrap text-xs">
          <span className="block max-w-40 truncate" title={docName}>{docName}</span>
          <span className="text-muted-foreground">Page {r.page ?? "—"}</span>
        </Td>
      </tr>
      {open && (
        <tr className={rowTone}>
          <Td />
          <Td colSpan={7} className="text-xs">
            <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[10rem_1fr]">
              <dt className="text-muted-foreground">Validation</dt><dd>{r.reason ?? "Not validated"}</dd>
              <dt className="text-muted-foreground">Printed reference</dt><dd>{r.reference_text ?? "None printed"}</dd>
              <dt className="text-muted-foreground">Source line</dt><dd className="font-mono">{r.source_line ?? "—"}</dd>
              <dt className="text-muted-foreground">Extraction confidence</dt><dd>{Math.round(r.extraction_confidence * 100)}%</dd>
              <dt className="text-muted-foreground">Review status</dt><dd>{r.review_status === "pending" ? "Pending review" : r.review_status === "not_required" ? "Not required" : r.review_status ?? "—"}</dd>
              {r.notes.length > 0 && (<><dt className="text-muted-foreground">Notes</dt><dd><ul className="list-disc pl-4">{r.notes.map((n) => <li key={n}>{n}</li>)}</ul></dd></>)}
            </dl>
          </Td>
        </tr>
      )}
    </>
  );
}

export function TestResultsView({ id }: { id: string }) {
  const { can, user } = useSession();
  const allowed = !user || can("medical:read");
  const assessment = useMedicalAssessment(id);
  const application = useApplicant(assessment.data?.application_id ?? "");
  const [filter, setFilter] = React.useState("all");
  const params = RESULT_FILTERS.find((f) => f.key === filter)?.params ?? {};
  const results = useTestResults(id, params);

  if (!allowed) {
    return <Card><EmptyState icon={Lock} title="Medical results are restricted">Viewing test results needs the medical:read permission.</EmptyState></Card>;
  }
  if (assessment.isLoading) return <Skeleton className="h-64" />;
  if (assessment.isError || !assessment.data) {
    return <Card><EmptyState title="Assessment not found">{(assessment.error as Error | null)?.message}</EmptyState></Card>;
  }
  const a = assessment.data;
  const s = a.validation_summary;
  const docs = new Map((application.data?.documents ?? []).map((d) => [d.id, d.original_filename]));
  const docName = (r: MedicalTestResult) =>
    r.document_id ? docs.get(r.document_id) ?? "Document" : r.section === "derived" ? "Calculated" : "—";
  const dqStatus = a.data_quality_status ? DATA_QUALITY_STATUS[a.data_quality_status] : null;
  const ecg = (a.extraction.ecg ?? []).filter((e) => e.kind === "interpretation");

  return (
    <>
      <PageHeader
        title="Medical test validation"
        description={
          <span>
            {application.data ? `${application.data.customer.full_name} · ${application.data.reference} · ` : ""}
            Assessment version {a.version} · {formatDate(a.finished_at ?? a.started_at, true)}
            {dqStatus && <> · Data quality: <Badge tone={dqStatus.tone}>{dqStatus.label}</Badge></>}
          </span>
        }
        actions={application.data && <Button variant="outline" asChild><Link href={`/applicants/${application.data.id}`}>Back to applicant</Link></Button>}
      />

      <div className="flex flex-col gap-4">
        {a.status === "failed" && (
          <div className="flex gap-2 rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />The assessment failed: {a.error}. Run it again from the applicant page.
          </div>
        )}
        {s && <SummaryCards s={s} active={filter} onPick={setFilter} />}

        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter results by status">
          {RESULT_FILTERS.map((f) => (
            <Button key={f.key} size="sm" variant={filter === f.key ? "default" : "outline"} onClick={() => setFilter(f.key)} aria-pressed={filter === f.key}>
              {f.label}
            </Button>
          ))}
        </div>

        <Card>
          {results.isLoading ? (
            <div className="flex flex-col gap-2 p-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-9" />)}</div>
          ) : results.isError ? (
            <EmptyState title="Results could not be loaded">{(results.error as Error).message}</EmptyState>
          ) : !results.data?.items.length ? (
            <EmptyState icon={Stethoscope} title="No results for this filter" />
          ) : (
            <Table>
              <thead>
                <tr>
                  <Th className="w-8"><span className="sr-only">Details</span></Th><Th>Test</Th><Th className="text-right">Current value</Th>
                  <Th>Reference range</Th><Th>Unit</Th><Th>Status</Th><Th>Reason</Th><Th>Source</Th>
                </tr>
              </thead>
              <tbody>{results.data.items.map((r) => <ResultRow key={r.id} r={r} docName={docName(r)} />)}</tbody>
            </Table>
          )}
        </Card>

        <DataQualityPanel assessmentId={a.id} summary={a.data_quality} docName={(d) => (d ? docs.get(d) ?? "Document" : "—")} />

        <div className="grid gap-4 md:grid-cols-2">
          {ecg.length > 0 && (
            <Card>
              <CardHeader><CardTitle className="inline-flex items-center gap-2"><HeartPulse className="size-4" />ECG interpretation (as printed)</CardTitle></CardHeader>
              <CardContent className="text-sm">
                {ecg.map((e, i) => <p key={i}>{e.text} <span className="text-xs text-muted-foreground">· page {e.page}</span></p>)}
                <p className="mt-2 text-xs text-muted-foreground">ECG text is extracted, not validated. Clinical review is part of medical analysis.</p>
              </CardContent>
            </Card>
          )}
        </div>

        <div className="flex gap-2 rounded-lg border bg-info-soft p-4 text-xs leading-relaxed text-info">
          <Stethoscope className="mt-0.5 size-4 shrink-0" />
          Each value is compared with the reference interval printed on the submitted report, respecting inclusive and
          exclusive limits. A failed test is not a diagnosis and never rejects the applicant automatically; eligibility is
          decided separately by an authorised underwriter.
        </div>
      </div>
    </>
  );
}
