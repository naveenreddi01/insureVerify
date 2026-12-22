"use client";

import { AlertCircle, AlertTriangle, Bot, CheckCircle2, CircleHelp, FileQuestion, MinusCircle, ShieldAlert, Sparkles, XCircle } from "lucide-react";

import { SeverityBadge } from "@/components/status-badges";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, toneClasses } from "@/components/ui/primitives";
import { useRunAssessment } from "@/hooks/use-claims";
import { FINDING_KIND, RECOMMENDATION } from "@/lib/constants";
import { cn, formatDate, formatMoney, humanize, percent } from "@/lib/utils";
import type { Assessment, ClaimDetail, Finding, FindingKind, PolicyCheck } from "@/types";

const REC_ICON = {
  recommended_for_approval: CheckCircle2,
  recommended_for_rejection: XCircle,
  manual_investigation_required: ShieldAlert,
  additional_documents_required: FileQuestion,
};

const CHECK_ICON: Record<PolicyCheck["status"], { icon: typeof CheckCircle2; cls: string; label: string }> = {
  pass: { icon: CheckCircle2, cls: "text-success", label: "Pass" },
  fail: { icon: XCircle, cls: "text-danger", label: "Not met" },
  warn: { icon: AlertTriangle, cls: "text-warning", label: "Review" },
  not_evaluable: { icon: MinusCircle, cls: "text-muted-foreground", label: "Not evaluable" },
};

const KIND_ORDER: FindingKind[] = [
  "potential_fraud_indicator",
  "inconsistency",
  "policy_violation",
  "missing_information",
  "data_quality",
  "verified_fact",
];

function RecommendationBanner({ a, currency }: { a: Assessment; currency: string }) {
  const r = RECOMMENDATION[a.recommendation];
  const Icon = REC_ICON[a.recommendation];
  return (
    <div className={cn("rounded-lg border p-5", toneClasses(r.tone))}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-start gap-3">
          <Icon className="mt-0.5 size-6 shrink-0" />
          <div>
            <p className="text-xs font-medium uppercase tracking-wide opacity-80">AI recommendation · advisory</p>
            <p className="text-lg font-semibold">{r.label}</p>
          </div>
        </div>
        <dl className="flex gap-6 text-sm text-foreground">
          <div>
            <dt className="text-xs text-muted-foreground">Confidence</dt>
            <dd className="tabular font-semibold">{percent(a.confidence)}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted-foreground">Risk score</dt>
            <dd className="tabular font-semibold">{percent(a.risk_score)}</dd>
          </div>
          {a.recommended_payable_amount && (
            <div>
              <dt className="text-xs text-muted-foreground">Indicative payable</dt>
              <dd className="tabular font-semibold">{formatMoney(a.recommended_payable_amount, currency)}</dd>
            </div>
          )}
        </dl>
      </div>
      <ul className="mt-3 list-disc space-y-1 pl-9 text-sm text-foreground">
        {a.rationale.map((x, i) => <li key={i}>{x}</li>)}
      </ul>
    </div>
  );
}

function FindingGroup({ kind, findings }: { kind: FindingKind; findings: Finding[] }) {
  const meta = FINDING_KIND[kind];
  if (!findings.length) return null;
  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <CardTitle>{meta.label}</CardTitle>
          <Badge tone={meta.tone}>{findings.length}</Badge>
        </div>
        <CardDescription>{meta.description}</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="divide-y">
          {findings.map((f) => (
            <li key={f.id} className="flex gap-3 py-2.5">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{f.title}</p>
                <p className="text-xs leading-relaxed text-muted-foreground">{f.detail}</p>
              </div>
              {kind !== "verified_fact" && <SeverityBadge severity={f.severity} />}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export function AssessmentPanel({ claim }: { claim: ClaimDetail }) {
  const run = useRunAssessment(claim.id);
  const a = claim.latest_assessment;
  const canRun = claim.allowed_actions.includes("assess");
  const processing = claim.documents.some((d) => d.status === "uploaded" || d.status === "processing");
  const newestDoc = claim.documents.reduce((m, d) => (d.created_at > m ? d.created_at : m), "");
  const stale = a && newestDoc > a.created_at;

  const runButton = canRun && (
    <Button onClick={() => run.mutate()} loading={run.isPending} disabled={processing}
            title={processing ? "Wait for document processing to finish" : undefined}>
      <Sparkles /> {a ? "Re-run verification" : "Run AI verification"}
    </Button>
  );

  if (!a) {
    return (
      <Card>
        <EmptyState icon={Bot} title="Not yet verified">
          <p>Run AI verification once the claim documents are uploaded and processed.</p>
          <div className="mt-4 flex justify-center">{runButton}</div>
        </EmptyState>
      </Card>
    );
  }

  const byKind = (k: FindingKind) => a.findings.filter((f) => f.kind === k && !(k === "verified_fact" && f.source === "policy_engine"));

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          Assessment v{a.version} · {formatDate(a.created_at, true)} · narrative by{" "}
          {a.llm_provider === "rules" ? "deterministic template" : `${a.llm_provider} / ${a.llm_model}`}
        </span>
        {runButton}
      </div>
      {stale && (
        <div className="flex items-center gap-2 rounded-md border border-warning/30 bg-warning-soft px-4 py-2.5 text-sm text-warning">
          <AlertCircle className="size-4" /> Documents were added after this assessment. Re-run verification before deciding.
        </div>
      )}

      <RecommendationBanner a={a} currency={claim.currency} />

      <Card>
        <CardHeader><CardTitle>Assessment summary</CardTitle></CardHeader>
        <CardContent><p className="text-sm leading-relaxed">{a.summary}</p></CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Policy condition checks</CardTitle>
          <CardDescription>Only conditions marked “rejection ground” can support a recommended rejection.</CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="divide-y">
            {a.policy_checks.map((c) => {
              const s = CHECK_ICON[c.status];
              return (
                <li key={c.code} className="flex gap-3 py-2.5">
                  <s.icon className={cn("mt-0.5 size-4 shrink-0", s.cls)} aria-label={s.label} />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium">
                      {c.title}
                      {c.status === "fail" && c.rejection_ground && <Badge tone="danger" className="ml-2">rejection ground</Badge>}
                    </p>
                    <p className="text-xs text-muted-foreground">{c.detail}</p>
                    {c.clause && <p className="text-[11px] text-muted-foreground">Clause: {c.clause}</p>}
                  </div>
                  <span className={cn("text-xs font-medium", s.cls)}>{s.label}</span>
                </li>
              );
            })}
          </ul>
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        {KIND_ORDER.map((k) => <FindingGroup key={k} kind={k} findings={byKind(k)} />)}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Agent workflow trace</CardTitle>
          <CardDescription>Steps executed by the LangGraph verification workflow</CardDescription>
        </CardHeader>
        <CardContent>
          <ol className="relative ml-2 border-l pl-5">
            {a.workflow_trace.map((t, i) => (
              <li key={i} className="mb-3 last:mb-0">
                <span className="absolute -left-1.5 mt-1.5 size-3 rounded-full border-2 border-card bg-primary" />
                <p className="text-sm font-medium">{humanize(t.node)}</p>
                <p className="text-xs text-muted-foreground">{t.note}</p>
              </li>
            ))}
          </ol>
        </CardContent>
      </Card>

      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <CircleHelp className="size-3.5" />
        Indicators and inconsistencies describe what was observed; they are not findings of fraud. The final decision rests with the claims officer.
      </p>
    </div>
  );
}
