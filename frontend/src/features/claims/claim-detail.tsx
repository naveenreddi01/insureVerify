"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Bot, FileText, Gavel, History, Info, Pencil } from "lucide-react";
import Link from "next/link";

import { CategoryLabel, RecommendationBadge, RiskMeter, StatusBadge } from "@/components/status-badges";
import { Button, Card, CardContent, CardHeader, CardTitle, EmptyState, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { AssessmentPanel } from "@/features/assessment/assessment-panel";
import { DecisionPanel } from "@/features/assessment/decision-panel";
import { AuditTimeline } from "@/features/claims/audit-timeline";
import { DocumentsPanel, RequiredDocuments } from "@/features/documents/documents-panel";
import { useClaim } from "@/hooks/use-claims";
import { formatDate, formatMoney, humanize } from "@/lib/utils";
import { api, ApiError } from "@/services/api";
import type { ClaimDetail } from "@/types";

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 text-sm">{children || "—"}</dd>
    </div>
  );
}

function Overview({ claim, required }: { claim: ClaimDetail; required: string[] }) {
  const p = claim.policy;
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader><CardTitle>Claim details</CardTitle></CardHeader>
        <CardContent>
          <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <Field label="Claimant">{claim.claimant_name}</Field>
            <Field label="Email">{claim.claimant_email}</Field>
            <Field label="Phone">{claim.claimant_phone}</Field>
            <Field label="Incident date">{formatDate(claim.incident_date)}</Field>
            <Field label="Claimed amount"><span className="tabular">{formatMoney(claim.claim_amount, claim.currency)}</span></Field>
            <Field label="Approved amount"><span className="tabular">{formatMoney(claim.approved_amount, claim.currency)}</span></Field>
            {Object.entries(claim.details).map(([k, v]) => <Field key={k} label={humanize(k)}>{String(v)}</Field>)}
            <Field label="Registered">{formatDate(claim.created_at, true)}</Field>
          </dl>
          {claim.description && (
            <div className="mt-5">
              <p className="text-xs text-muted-foreground">Description</p>
              <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed">{claim.description}</p>
            </div>
          )}
        </CardContent>
      </Card>
      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader><CardTitle>Policy</CardTitle></CardHeader>
          <CardContent>
            {p ? (
              <dl className="grid grid-cols-2 gap-3">
                <Field label="Policy no.">{p.policy_number}</Field>
                <Field label="Holder">{p.holder_name}</Field>
                <Field label="Product">{p.product_name}</Field>
                <Field label="Sum insured"><span className="tabular">{formatMoney(p.sum_insured, p.currency)}</span></Field>
                <Field label="Deductible"><span className="tabular">{formatMoney(p.deductible, p.currency)}</span></Field>
                <Field label="Cover">{formatDate(p.start_date)} – {formatDate(p.end_date)}</Field>
              </dl>
            ) : (
              <p className="flex gap-2 text-sm text-warning">
                <Info className="mt-0.5 size-4 shrink-0" /> Policy {claim.policy_number} was not found in policy records. Coverage cannot be verified.
              </p>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Required documents</CardTitle></CardHeader>
          <CardContent><RequiredDocuments claim={claim} required={required} /></CardContent>
        </Card>
      </div>
    </div>
  );
}

export function ClaimDetailView({ id }: { id: string }) {
  const { data: claim, isLoading, error } = useClaim(id);
  const meta = useQuery({ queryKey: ["meta"], queryFn: api.meta, staleTime: Infinity });

  if (error) {
    return (
      <Card>
        <EmptyState icon={FileText} title={error instanceof ApiError && error.status === 404 ? "Claim not found" : "Could not load claim"}>
          <Link className="text-primary underline" href="/claims">Back to claims</Link>
        </EmptyState>
      </Card>
    );
  }
  if (isLoading || !claim) return <Skeleton className="h-96" />;

  const required = meta.data?.required_documents[claim.category] ?? [];
  const findingsCount = claim.latest_assessment?.findings.filter((f) => f.kind !== "verified_fact").length ?? 0;

  return (
    <>
      <Link href="/claims" className="mb-3 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-3.5" /> Claims
      </Link>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{claim.claim_number}</h1>
            <StatusBadge status={claim.status} />
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
            <CategoryLabel category={claim.category} />
            <span>{claim.claimant_name}</span>
            <span className="tabular font-medium text-foreground">{formatMoney(claim.claim_amount, claim.currency)}</span>
            <RecommendationBadge value={claim.latest_recommendation} />
            <RiskMeter value={claim.risk_score} />
          </div>
        </div>
        {claim.allowed_actions.includes("edit") && (
          <Button variant="outline" asChild>
            <Link href={`/claims/${claim.id}/edit`}><Pencil /> Edit</Link>
          </Button>
        )}
      </div>

      <Tabs defaultValue={claim.latest_assessment ? "assessment" : claim.documents.length ? "documents" : "overview"}>
        <TabsList className="mb-4">
          <TabsTrigger value="overview"><Info className="size-3.5" />Overview</TabsTrigger>
          <TabsTrigger value="documents"><FileText className="size-3.5" />Documents ({claim.documents.length})</TabsTrigger>
          <TabsTrigger value="assessment"><Bot className="size-3.5" />AI assessment{findingsCount ? ` (${findingsCount})` : ""}</TabsTrigger>
          <TabsTrigger value="decision"><Gavel className="size-3.5" />Decision</TabsTrigger>
          <TabsTrigger value="audit"><History className="size-3.5" />Audit trail</TabsTrigger>
        </TabsList>
        <TabsContent value="overview"><Overview claim={claim} required={required} /></TabsContent>
        <TabsContent value="documents"><DocumentsPanel claim={claim} required={required} /></TabsContent>
        <TabsContent value="assessment"><AssessmentPanel claim={claim} /></TabsContent>
        <TabsContent value="decision"><DecisionPanel claim={claim} /></TabsContent>
        <TabsContent value="audit"><AuditTimeline claimId={claim.id} /></TabsContent>
      </Tabs>
    </>
  );
}
