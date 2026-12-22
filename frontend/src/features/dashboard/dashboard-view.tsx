"use client";

import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileSearch,
  FileStack,
  IndianRupee,
  Search,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { PageHeader } from "@/components/layout/app-shell";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Skeleton } from "@/components/ui/primitives";
import { useDashboard } from "@/hooks/use-claims";
import { CATEGORIES } from "@/lib/constants";
import { formatCompactMoney, formatDate, formatMoney } from "@/lib/utils";
import type { Dashboard } from "@/types";

// Validated categorical slot 1 (single-series charts) and recessive chart inks.
const SERIES = "#257de0";
const GRID = "#e2e8f0";
const AXIS_TEXT = "#64748b";

function StatTile({ label, value, icon: Icon, href, hint }: { label: string; value: string | number; icon: LucideIcon; href?: string; hint?: string }) {
  const body = (
    <Card className="h-full p-4 transition hover:border-primary/40">
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-muted-foreground">{label}</p>
        <Icon className="size-4 text-muted-foreground" aria-hidden />
      </div>
      <p className="tabular mt-2 text-2xl font-semibold tracking-tight">{value}</p>
      {hint && <p className="mt-0.5 text-[11px] text-muted-foreground">{hint}</p>}
    </Card>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

function monthLabel(m: string) {
  return new Date(`${m}-01T00:00:00`).toLocaleString("en-IN", { month: "short" });
}

function MonthlyTooltip({ active, payload }: { active?: boolean; payload?: { payload: Dashboard["monthly"][number] }[] }) {
  if (!active || !payload?.length) return null;
  const d = payload[0].payload;
  return (
    <div className="rounded-md border bg-card px-3 py-2 text-xs shadow-md">
      <p className="font-medium">{new Date(`${d.month}-01T00:00:00`).toLocaleString("en-IN", { month: "long", year: "numeric" })}</p>
      <p className="tabular mt-1">{d.claims} claims · {formatMoney(d.amount)}</p>
      <p className="tabular text-muted-foreground">{d.approved} approved · {d.rejected} rejected</p>
    </div>
  );
}

/** Ranked horizontal bars as plain HTML: one hue, direct value labels, native tooltip. */
function CategoryBars({ rows }: { rows: { category: string; label: string; claims: number; amount: string }[] }) {
  const max = Math.max(1, ...rows.map((r) => r.claims));
  if (!rows.length) return <p className="text-sm text-muted-foreground">No claims yet.</p>;
  return (
    <ul className="space-y-3" aria-label="Claims per insurance category">
      {rows.map((r) => (
        <li key={r.category}>
          <Link href={`/claims?category=${r.category}`} className="group grid grid-cols-[5rem_1fr_2.5rem] items-center gap-3 text-sm"
                title={`${r.label}: ${r.claims} claims · ${formatMoney(r.amount)}`}>
            <span className="text-muted-foreground group-hover:text-foreground">{r.label}</span>
            <span className="h-5 rounded-r bg-muted/60">
              <span className="block h-full rounded-r transition-opacity group-hover:opacity-80"
                    style={{ width: `${(r.claims / max) * 100}%`, background: SERIES }} />
            </span>
            <span className="tabular text-right font-medium">{r.claims}</span>
          </Link>
          <p className="ml-[5.75rem] mt-0.5 text-[11px] text-muted-foreground tabular">{formatMoney(r.amount)} claimed</p>
        </li>
      ))}
    </ul>
  );
}

export function DashboardView() {
  const { data, isLoading } = useDashboard();

  if (isLoading || !data) {
    return (
      <>
        <PageHeader title="Dashboard" />
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      </>
    );
  }
  const k = data.kpis;
  const categories = data.categories.map((c) => ({ ...c, label: CATEGORIES.find((x) => x.value === c.category)?.label ?? c.category }));

  return (
    <>
      <PageHeader title="Dashboard" description="Claims portfolio, AI verification outcomes and recent activity." />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Total claims" value={k.total_claims} icon={FileStack} href="/claims" />
        <StatTile label="Pending claims" value={k.pending_claims} icon={Clock} hint={`${k.awaiting_documents} awaiting documents`} />
        <StatTile label="Documents under verification" value={k.documents_under_verification} icon={FileSearch} />
        <StatTile label="Total claimed" value={formatCompactMoney(k.total_claim_amount)} icon={IndianRupee}
                  hint={`${formatCompactMoney(k.approved_amount)} approved`} />
        <StatTile label="Recommended for approval" value={k.recommended_for_approval} icon={CheckCircle2}
                  href="/claims?recommendation=recommended_for_approval" hint="Open claims awaiting officer sign-off" />
        <StatTile label="Requiring investigation" value={k.requiring_investigation} icon={Search}
                  href="/claims?recommendation=manual_investigation_required" />
        <StatTile label="Recommended for rejection" value={k.recommended_for_rejection} icon={XCircle}
                  href="/claims?recommendation=recommended_for_rejection" />
        <StatTile label="Awaiting documents" value={k.awaiting_documents} icon={AlertTriangle} href="/claims?status=awaiting_documents" />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-5">
        <Card className="lg:col-span-3">
          <CardHeader>
            <CardTitle>Monthly claims</CardTitle>
            <CardDescription>Claims by incident month, last 12 months</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.monthly} margin={{ top: 8, right: 4, left: -20, bottom: 0 }}>
                <CartesianGrid vertical={false} stroke={GRID} />
                <XAxis dataKey="month" tickFormatter={monthLabel} tick={{ fill: AXIS_TEXT, fontSize: 11 }} tickLine={false} axisLine={{ stroke: GRID }} />
                <YAxis allowDecimals={false} tick={{ fill: AXIS_TEXT, fontSize: 11 }} tickLine={false} axisLine={false} />
                <Tooltip cursor={{ fill: "#f1f5f9" }} content={<MonthlyTooltip />} />
                <Bar dataKey="claims" name="Claims" fill={SERIES} radius={[4, 4, 0, 0]} maxBarSize={28} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Insurance category distribution</CardTitle>
            <CardDescription>Number of claims per category</CardDescription>
          </CardHeader>
          <CardContent>
            <CategoryBars rows={categories} />
          </CardContent>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader>
          <CardTitle>Recent claim activity</CardTitle>
        </CardHeader>
        <CardContent>
          {data.recent_activity.length === 0 ? (
            <p className="text-sm text-muted-foreground">No activity yet.</p>
          ) : (
            <ul className="divide-y">
              {data.recent_activity.map((a) => (
                <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm">
                  <span>
                    {a.claim_number ? (
                      <Link href={`/claims/${a.entity_id}`} className="mr-2 font-medium text-primary hover:underline">
                        {a.claim_number}
                      </Link>
                    ) : null}
                    {a.message}
                  </span>
                  <span className="text-xs text-muted-foreground">{formatDate(a.created_at, true)}</span>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </>
  );
}
