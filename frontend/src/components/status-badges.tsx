import { Badge } from "@/components/ui/primitives";
import { CATEGORIES, RECOMMENDATION, STATUS_LABEL, type Tone } from "@/lib/constants";
import type { ClaimStatus, InsuranceCategory, Recommendation, Severity } from "@/types";

const STATUS_TONE: Record<ClaimStatus, Tone> = {
  draft: "neutral",
  submitted: "neutral",
  under_verification: "info",
  ai_assessed: "info",
  awaiting_documents: "warning",
  under_investigation: "warning",
  approved: "success",
  rejected: "danger",
  closed: "neutral",
};

export function StatusBadge({ status }: { status: ClaimStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{STATUS_LABEL[status]}</Badge>;
}

export function RecommendationBadge({ value, short }: { value: Recommendation | null; short?: boolean }) {
  if (!value) return <span className="text-xs text-muted-foreground">Not assessed</span>;
  const r = RECOMMENDATION[value];
  return <Badge tone={r.tone}>{short ? r.short : r.label}</Badge>;
}

export function CategoryLabel({ category }: { category: InsuranceCategory }) {
  const c = CATEGORIES.find((x) => x.value === category)!;
  return (
    <span className="inline-flex items-center gap-1.5 text-sm">
      <c.icon className="size-3.5 text-muted-foreground" />
      {c.label}
    </span>
  );
}

const SEVERITY_TONE: Record<Severity, Tone> = { info: "neutral", low: "info", medium: "warning", high: "danger" };
export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Badge tone={SEVERITY_TONE[severity]}>{severity}</Badge>;
}

export function RiskMeter({ value }: { value: number | null }) {
  if (value === null) return <span className="text-xs text-muted-foreground">—</span>;
  const pct = Math.round(value * 100);
  const color = value >= 0.6 ? "bg-danger" : value >= 0.3 ? "bg-warning" : "bg-success";
  return (
    <span className="inline-flex items-center gap-2" title={`Risk score ${pct}%`}>
      <span className="h-1.5 w-14 overflow-hidden rounded-full bg-muted">
        <span className={`block h-full ${color}`} style={{ width: `${Math.max(pct, 3)}%` }} />
      </span>
      <span className="tabular text-xs text-muted-foreground">{pct}%</span>
    </span>
  );
}
