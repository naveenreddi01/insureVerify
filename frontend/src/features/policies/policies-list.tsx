"use client";

import { useQuery } from "@tanstack/react-query";
import { FilePlus2, FileText, Plus, Search } from "lucide-react";
import Link from "next/link";
import * as React from "react";

import { Badge, Button, Card, EmptyState, Input, Select, Skeleton, Table, Td, Th } from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { useDebounced } from "@/hooks/use-debounced";
import { CATEGORIES } from "@/lib/constants";
import { formatDate, formatMoney } from "@/lib/utils";
import { api } from "@/services/api";
import type { InsuranceCategory, Policy } from "@/types";

function coverState(p: Policy): { label: string; tone: "success" | "warning" | "danger" | "neutral" } {
  const today = new Date().toISOString().slice(0, 10);
  if (!p.is_active) return { label: "Inactive", tone: "neutral" };
  if (p.end_date < today) return { label: "Expired", tone: "danger" };
  if (p.start_date > today) return { label: "Not started", tone: "warning" };
  if (!p.premium_paid) return { label: "Premium due", tone: "warning" };
  return { label: "In force", tone: "success" };
}

export function PoliciesList() {
  const { can } = useSession();
  const [q, setQ] = React.useState("");
  const [category, setCategory] = React.useState<InsuranceCategory | "">("");
  const debounced = useDebounced(q.trim(), 300);
  const policies = useQuery({
    queryKey: ["policies", "list", debounced, category],
    queryFn: () => api.policies(debounced || undefined, category || undefined),
    placeholderData: (prev) => prev,
  });

  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 border-b p-4">
        <div className="relative min-w-56 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
          <Input className="pl-8" placeholder="Search by policy number or holder" value={q} onChange={(e) => setQ(e.target.value)}
                 aria-label="Search policies" />
        </div>
        <Select className="w-44" value={category} onChange={(e) => setCategory(e.target.value as InsuranceCategory | "")}
                aria-label="Filter by category">
          <option value="">All categories</option>
          {CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </Select>
        {can("policy:manage") && (
          <Button asChild><Link href="/policies/new"><Plus />New policy</Link></Button>
        )}
      </div>
      {policies.isLoading ? (
        <div className="flex flex-col gap-2 p-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-9" />)}</div>
      ) : policies.isError ? (
        <EmptyState icon={FileText} title="Policies could not be loaded">{(policies.error as Error).message}</EmptyState>
      ) : !policies.data?.length ? (
        <EmptyState icon={FileText} title="No policies found">
          {can("policy:manage") ? <Link className="underline" href="/policies/new">Create a policy</Link> : "Try a different search."}
        </EmptyState>
      ) : (
        <Table>
          <thead>
            <tr><Th>Policy</Th><Th>Category</Th><Th>Holder</Th><Th>Product</Th><Th className="text-right">Sum insured</Th>
              <Th>Cover</Th><Th>Status</Th><Th /></tr>
          </thead>
          <tbody>
            {policies.data.map((p) => {
              const s = coverState(p);
              return (
                <tr key={p.id} className="hover:bg-muted/40">
                  <Td className="font-medium">{p.policy_number}</Td>
                  <Td>{CATEGORIES.find((c) => c.value === p.category)?.label ?? p.category}</Td>
                  <Td>{p.holder_name}{p.customer_id ? "" : <span className="ml-1 text-xs text-muted-foreground">(no customer)</span>}</Td>
                  <Td>{p.product_name}</Td>
                  <Td className="tabular text-right">{formatMoney(p.sum_insured)}</Td>
                  <Td className="whitespace-nowrap">{formatDate(p.start_date)} – {formatDate(p.end_date)}</Td>
                  <Td><Badge tone={s.tone}>{s.label}</Badge></Td>
                  <Td className="text-right">
                    {can("claim:write") && (
                      <Button size="sm" variant="outline" asChild>
                        <Link href={`/claims/new?policy=${encodeURIComponent(p.policy_number)}&category=${p.category}`}>
                          <FilePlus2 />New claim
                        </Link>
                      </Button>
                    )}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
      {policies.data && policies.data.length >= 50 && (
        <p className="border-t p-3 text-xs text-muted-foreground">Showing the 50 most recent matches. Refine the search to find others.</p>
      )}
    </Card>
  );
}
