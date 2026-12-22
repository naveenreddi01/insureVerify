"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Gavel, Lock, UserCheck } from "lucide-react";
import { useForm, useWatch } from "react-hook-form";

import { RecommendationBadge } from "@/components/status-badges";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, FormField, Input, Textarea } from "@/components/ui/primitives";
import { useDecide } from "@/hooks/use-claims";
import { RECOMMENDATION } from "@/lib/constants";
import { decisionSchema, isOverride, type DecisionValues } from "@/lib/schemas";
import { cn, formatDate, formatMoney, humanize } from "@/lib/utils";
import { ApiError } from "@/services/api";
import type { ClaimDetail, OfficerDecision, Recommendation } from "@/types";

const OPTIONS: { value: OfficerDecision; label: string; description: string }[] = [
  { value: "approve", label: "Approve", description: "Settle the claim for the approved amount" },
  { value: "reject", label: "Reject", description: "Cite the policy clause relied upon" },
  { value: "request_documents", label: "Request documents", description: "Ask the claimant for more evidence" },
  { value: "refer_investigation", label: "Refer to investigation", description: "Send to the investigation unit" },
];

// Pre-select the option matching the AI recommendation; the officer still has to justify it.
const DEFAULT_DECISION: Record<Recommendation, OfficerDecision> = {
  recommended_for_approval: "approve",
  recommended_for_rejection: "reject",
  manual_investigation_required: "refer_investigation",
  additional_documents_required: "request_documents",
};

function DecisionForm({ claim }: { claim: ClaimDetail }) {
  const a = claim.latest_assessment;
  const decide = useDecide(claim.id);
  const form = useForm<DecisionValues>({
    resolver: zodResolver(decisionSchema),
    defaultValues: {
      decision: DEFAULT_DECISION[a?.recommendation ?? "recommended_for_approval"],
      reason: "",
      approved_amount: a?.recommended_payable_amount ?? claim.claim_amount,
      acknowledge_ai_override: false,
    },
  });
  const { register, handleSubmit, formState, control, setError } = form;
  const decision = useWatch({ control, name: "decision" });
  const ack = useWatch({ control, name: "acknowledge_ai_override" });
  const override = isOverride(decision, a?.recommendation);
  const finalNeedsAssessment = (decision === "approve" || decision === "reject") && !a;

  const submit = handleSubmit((v) => {
    decide.mutate(
      { ...v, approved_amount: v.decision === "approve" && v.approved_amount ? v.approved_amount : null },
      { onError: (e) => setError("root", { message: e instanceof ApiError ? e.message : "Could not record decision" }) },
    );
  });

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <fieldset>
        <legend className="mb-2 text-xs font-medium">Decision</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {OPTIONS.map((o) => (
            <label key={o.value}
                   className={cn("flex cursor-pointer gap-3 rounded-md border p-3 text-sm transition",
                                 decision === o.value ? "border-primary bg-accent" : "hover:bg-muted")}>
              <input type="radio" value={o.value} className="mt-0.5 accent-[var(--color-primary)]" {...register("decision")} />
              <span>
                <span className="font-medium">{o.label}</span>
                <span className="block text-xs text-muted-foreground">{o.description}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      {decision === "approve" && (
        <FormField label="Approved amount (INR)" htmlFor="approved_amount" error={formState.errors.approved_amount?.message}
                   hint={a?.recommended_payable_amount ? `AI indicative payable after deductible/co-pay: ${formatMoney(a.recommended_payable_amount)}` : undefined}>
          <Input id="approved_amount" type="number" min="0" step="0.01" className="max-w-52" {...register("approved_amount")} />
        </FormField>
      )}

      <FormField label="Reason / justification" htmlFor="reason" error={formState.errors.reason?.message}
                 hint={decision === "reject" ? "State the specific policy condition or clause that is not satisfied." : "Recorded in the audit trail."}>
        <Textarea id="reason" rows={4} aria-invalid={!!formState.errors.reason} {...register("reason")} />
      </FormField>

      {override && a && (
        <label className="flex gap-3 rounded-md border border-warning/30 bg-warning-soft p-3 text-sm">
          <input type="checkbox" className="mt-0.5" {...register("acknowledge_ai_override")} />
          <span>
            This decision differs from the AI recommendation (<strong>{RECOMMENDATION[a.recommendation].label}</strong>). I have
            reviewed the findings and documented my reasons above.
          </span>
        </label>
      )}

      {finalNeedsAssessment && <p className="text-sm text-warning">Run AI verification before approving or rejecting.</p>}
      {formState.errors.root && <p className="text-sm text-danger">{formState.errors.root.message}</p>}

      <Button type="submit" loading={decide.isPending} disabled={(override && !ack) || finalNeedsAssessment}
              variant={decision === "reject" ? "danger" : decision === "approve" ? "success" : "default"}>
        <Gavel /> Record decision
      </Button>
    </form>
  );
}

export function DecisionPanel({ claim }: { claim: ClaimDetail }) {
  const canDecide = claim.allowed_actions.includes("decide");
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader>
          <CardTitle>Officer decision</CardTitle>
          <CardDescription>The AI recommendation is advisory. Only an authorised claims officer can decide this claim.</CardDescription>
        </CardHeader>
        <CardContent>
          {canDecide ? (
            <DecisionForm claim={claim} />
          ) : (
            <div className="flex items-start gap-3 rounded-md bg-muted p-4 text-sm text-muted-foreground">
              <Lock className="mt-0.5 size-4 shrink-0" />
              {["approved", "rejected", "closed"].includes(claim.status)
                ? "This claim has a final decision and is locked."
                : "You can't decide this claim. Decisions require the claims officer role, and officers can't decide claims they registered themselves (four-eyes rule)."}
            </div>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Decision history</CardTitle></CardHeader>
        <CardContent>
          {claim.decisions.length === 0 ? (
            <p className="text-sm text-muted-foreground">No decisions yet.</p>
          ) : (
            <ul className="space-y-4">
              {claim.decisions.map((d) => (
                <li key={d.id} className="text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{humanize(d.decision)}</span>
                    {d.approved_amount && <span className="tabular">{formatMoney(d.approved_amount)}</span>}
                    {d.overrides_ai && <Badge tone="warning">overrode AI</Badge>}
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">{d.reason}</p>
                  <p className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                    <UserCheck className="size-3" /> {d.decided_by.display_name} · {formatDate(d.created_at, true)} · AI:{" "}
                    <RecommendationBadge value={d.ai_recommendation} short />
                  </p>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
