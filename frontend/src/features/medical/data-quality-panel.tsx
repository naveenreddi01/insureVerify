"use client";

import { ShieldAlert } from "lucide-react";
import * as React from "react";

import { Badge, Button, Card, CardContent, CardHeader, CardTitle, EmptyState, Skeleton, Table, Td, Th } from "@/components/ui/primitives";
import { useDataQualityIssues } from "@/hooks/use-medical";
import { DATA_QUALITY_STATUS, ISSUE_FILTERS, ISSUE_TYPE, requirementLabel, SEVERITY } from "@/lib/medical";
import { cn } from "@/lib/utils";
import type { DataQualityRequirements, DataQualitySummary } from "@/types";

function Requirements({ r }: { r: DataQualityRequirements | null }) {
  if (!r) return null;
  if (!r.configured) {
    return <p className="text-xs text-muted-foreground">{r.message ?? "No required test list is configured for this product."}</p>;
  }
  const list = (codes: string[] | undefined) => (codes?.length ? codes.map(requirementLabel).join(", ") : "none");
  return (
    <dl className="grid gap-x-3 gap-y-1 text-xs sm:grid-cols-[11rem_1fr]">
      <dt className="text-muted-foreground">Required tests (v{r.version})</dt><dd>{list(r.required)}</dd>
      <dt className="text-muted-foreground">Missing</dt><dd className={cn(r.missing?.length && "font-medium text-warning")}>{list(r.missing)}</dd>
      <dt className="text-muted-foreground">Printed without a value</dt><dd>{list(r.present_without_value)}</dd>
      {r.source && (<><dt className="text-muted-foreground">Source</dt><dd>{r.source}</dd></>)}
    </dl>
  );
}

/** Data-quality status and issues of an assessment. Every issue cites its document and page and waits for review. */
export function DataQualityPanel({ assessmentId, summary, docName }: {
  assessmentId: string;
  summary: DataQualitySummary | null;
  docName: (documentId: string | null) => string;
}) {
  const [filter, setFilter] = React.useState("all");
  const params = ISSUE_FILTERS.find((f) => f.key === filter)?.params ?? {};
  const issues = useDataQualityIssues(assessmentId, params);

  if (!summary?.status) {
    return (
      <Card>
        <CardHeader><CardTitle>Data quality</CardTitle></CardHeader>
        <CardContent className="text-sm text-muted-foreground">
          Not checked for this assessment version. Run the assessment again to check data quality.
        </CardContent>
      </Card>
    );
  }
  const st = DATA_QUALITY_STATUS[summary.status];
  return (
    <Card>
      <CardHeader className="gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="inline-flex items-center gap-2"><ShieldAlert className="size-4" />Data quality</CardTitle>
          <Badge tone={st.tone}>{st.label}</Badge>
        </div>
        <p className="text-xs text-muted-foreground">
          {st.hint} {summary.total_issues} issue{summary.total_issues === 1 ? "" : "s"}: {summary.high} high · {summary.medium} medium ·{" "}
          {summary.low} low · {summary.pending_review} pending review
          {summary.min_ocr_confidence != null && ` · OCR confidence threshold ${Math.round(summary.min_ocr_confidence * 100)}%`}
        </p>
        <Requirements r={summary.requirements} />
      </CardHeader>
      <CardContent className="flex flex-col gap-3 p-0">
        <div className="flex flex-wrap gap-1.5 px-4" role="group" aria-label="Filter data-quality issues by severity">
          {ISSUE_FILTERS.map((f) => (
            <Button key={f.key} size="sm" variant={filter === f.key ? "default" : "outline"} aria-pressed={filter === f.key}
                    onClick={() => setFilter(f.key)}>{f.label}</Button>
          ))}
        </div>
        {issues.isLoading ? (
          <div className="flex flex-col gap-2 p-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-8" />)}</div>
        ) : issues.isError ? (
          <EmptyState title="Issues could not be loaded">{(issues.error as Error).message}</EmptyState>
        ) : !issues.data?.items.length ? (
          <EmptyState title="No issues for this filter" />
        ) : (
          <Table>
            <thead>
              <tr><Th>Severity</Th><Th>Issue</Th><Th>Description</Th><Th>Source</Th><Th>Review</Th></tr>
            </thead>
            <tbody>
              {issues.data.items.map((i) => (
                <tr key={i.id} className="align-top">
                  <Td><Badge tone={SEVERITY[i.severity].tone}>{SEVERITY[i.severity].label}</Badge></Td>
                  <Td className="whitespace-nowrap font-medium">{ISSUE_TYPE[i.issue_type] ?? i.issue_type}</Td>
                  <Td className="min-w-72 text-sm">{i.message}</Td>
                  <Td className="whitespace-nowrap text-xs">
                    {i.document_id ? (
                      <>
                        <span className="block max-w-40 truncate" title={docName(i.document_id)}>{docName(i.document_id)}</span>
                        <span className="text-muted-foreground">{i.page ? `Page ${i.page}` : "Whole document"}</span>
                      </>
                    ) : <span className="text-muted-foreground">Application</span>}
                  </Td>
                  <Td className="whitespace-nowrap text-xs">{i.review_status === "pending" ? "Pending review" : i.review_status}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
