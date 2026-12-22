"use client";

import { ChevronLeft, ChevronRight, FilePlus2, FileStack, Paperclip, Search, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { PageHeader } from "@/components/layout/app-shell";
import { CategoryLabel, RecommendationBadge, RiskMeter, StatusBadge } from "@/components/status-badges";
import { Button, Card, EmptyState, Input, Select, Skeleton, Table, Td, Th } from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { useClaims } from "@/hooks/use-claims";
import { useDebounced } from "@/hooks/use-debounced";
import { CATEGORIES, RECOMMENDATION, STATUS_LABEL } from "@/lib/constants";
import { formatDate, formatMoney } from "@/lib/utils";

const PAGE_SIZE = 20;

export function ClaimsList() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { can } = useSession();

  const get = (k: string) => params.get(k) ?? "";
  const [q, setQ] = React.useState(get("q"));
  const debouncedQ = useDebounced(q, 300);

  const setParam = React.useCallback(
    (updates: Record<string, string>) => {
      const next = new URLSearchParams(params.toString());
      for (const [k, v] of Object.entries(updates)) (v ? next.set(k, v) : next.delete(k));
      if (!("page" in updates)) next.delete("page");
      router.replace(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [params, pathname, router],
  );

  React.useEffect(() => {
    if (debouncedQ !== get("q")) setParam({ q: debouncedQ });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedQ]);

  const page = Number(get("page") || 1);
  const filters = {
    q: get("q"),
    category: get("category"),
    status: get("status"),
    recommendation: get("recommendation"),
    date_from: get("date_from"),
    date_to: get("date_to"),
    sort: get("sort") || "-created_at",
    page,
    page_size: PAGE_SIZE,
  };
  const { data, isLoading, isFetching } = useClaims(filters);
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const hasFilters = ["q", "category", "status", "recommendation", "date_from", "date_to"].some((k) => get(k));

  return (
    <>
      <PageHeader
        title="Claims"
        description={data ? `${data.total} claim${data.total === 1 ? "" : "s"}` : "Search and filter claims"}
        actions={
          can("claim:write") && (
            <Button asChild>
              <Link href="/claims/new">
                <FilePlus2 /> New claim
              </Link>
            </Button>
          )
        }
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative min-w-60 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
          <Input
            aria-label="Search claims"
            placeholder="Search claim no., claimant, policy no., description"
            className="pl-8"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        <Select aria-label="Category" className="w-36" value={get("category")} onChange={(e) => setParam({ category: e.target.value })}>
          <option value="">All categories</option>
          {CATEGORIES.map((c) => (
            <option key={c.value} value={c.value}>{c.label}</option>
          ))}
        </Select>
        <Select aria-label="Status" className="w-44" value={get("status")} onChange={(e) => setParam({ status: e.target.value })}>
          <option value="">All statuses</option>
          {Object.entries(STATUS_LABEL).map(([v, l]) => (
            <option key={v} value={v}>{l}</option>
          ))}
        </Select>
        <Select aria-label="AI recommendation" className="w-52" value={get("recommendation")}
                onChange={(e) => setParam({ recommendation: e.target.value })}>
          <option value="">All recommendations</option>
          {Object.entries(RECOMMENDATION).map(([v, r]) => (
            <option key={v} value={v}>{r.label}</option>
          ))}
        </Select>
        <Input aria-label="Incident from" type="date" className="w-38" value={get("date_from")} onChange={(e) => setParam({ date_from: e.target.value })} />
        <Input aria-label="Incident to" type="date" className="w-38" value={get("date_to")} onChange={(e) => setParam({ date_to: e.target.value })} />
        <Select aria-label="Sort" className="w-40" value={filters.sort} onChange={(e) => setParam({ sort: e.target.value })}>
          <option value="-created_at">Newest first</option>
          <option value="created_at">Oldest first</option>
          <option value="-claim_amount">Highest amount</option>
          <option value="-risk_score">Highest risk</option>
          <option value="-incident_date">Latest incident</option>
        </Select>
        {hasFilters && (
          <Button variant="ghost" size="sm" onClick={() => { setQ(""); router.replace(pathname); }}>
            <X /> Clear
          </Button>
        )}
      </div>

      <Card className={isFetching && !isLoading ? "opacity-70 transition" : ""}>
        {isLoading ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-10" />)}
          </div>
        ) : !data?.items.length ? (
          <EmptyState icon={FileStack} title="No claims match these filters">
            {hasFilters ? "Try removing a filter." : "Create the first claim to get started."}
          </EmptyState>
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Claim</Th>
                <Th>Claimant</Th>
                <Th>Category</Th>
                <Th>Incident</Th>
                <Th className="text-right">Amount</Th>
                <Th>Status</Th>
                <Th>AI recommendation</Th>
                <Th>Risk</Th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((c) => (
                <tr key={c.id} className="cursor-pointer hover:bg-muted/60" onClick={() => router.push(`/claims/${c.id}`)}>
                  <Td>
                    <Link href={`/claims/${c.id}`} className="font-medium text-primary hover:underline" onClick={(e) => e.stopPropagation()}>
                      {c.claim_number}
                    </Link>
                    <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
                      {c.policy_number}
                      {c.document_count > 0 && (
                        <span className="inline-flex items-center gap-0.5"> · <Paperclip className="size-3" />{c.document_count}</span>
                      )}
                    </div>
                  </Td>
                  <Td>{c.claimant_name}</Td>
                  <Td><CategoryLabel category={c.category} /></Td>
                  <Td className="whitespace-nowrap">{formatDate(c.incident_date)}</Td>
                  <Td className="tabular text-right whitespace-nowrap">{formatMoney(c.claim_amount, c.currency)}</Td>
                  <Td><StatusBadge status={c.status} /></Td>
                  <Td><RecommendationBadge value={c.latest_recommendation} short /></Td>
                  <Td><RiskMeter value={c.risk_score} /></Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
        {data && data.total > PAGE_SIZE && (
          <div className="flex items-center justify-between border-t px-4 py-3 text-xs text-muted-foreground">
            <span>Page {page} of {pages}</span>
            <div className="flex gap-1">
              <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setParam({ page: String(page - 1) })} aria-label="Previous page">
                <ChevronLeft />
              </Button>
              <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setParam({ page: String(page + 1) })} aria-label="Next page">
                <ChevronRight />
              </Button>
            </div>
          </div>
        )}
      </Card>
    </>
  );
}
