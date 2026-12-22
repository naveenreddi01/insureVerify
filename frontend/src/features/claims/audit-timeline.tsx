"use client";

import { useQuery } from "@tanstack/react-query";

import { Card, CardContent, CardHeader, CardTitle, Skeleton, Table, Td, Th } from "@/components/ui/primitives";
import { useClaimAudit } from "@/hooks/use-claims";
import { formatDate, humanize } from "@/lib/utils";
import { api } from "@/services/api";
import type { AuditEntry } from "@/types";

function summarize(e: AuditEntry) {
  const d = e.data as Record<string, unknown>;
  const parts: string[] = [];
  if (d.filename) parts.push(String(d.filename));
  if (d.recommendation) parts.push(humanize(String(d.recommendation)));
  if (d.risk_score !== undefined) parts.push(`risk ${Math.round(Number(d.risk_score) * 100)}%`);
  if (d.approved_amount) parts.push(`amount ${d.approved_amount}`);
  if (d.overrides_ai) parts.push("overrode AI");
  if (d.reason) parts.push(`“${String(d.reason)}”`);
  if (d.changes) parts.push(`changed ${Object.keys(d.changes as object).join(", ")}`);
  if (d.status) parts.push(humanize(String(d.status)));
  return parts.join(" · ");
}

export function AuditTimeline({ claimId }: { claimId: string }) {
  const { data, isLoading } = useClaimAudit(claimId);
  return (
    <Card>
      <CardHeader><CardTitle>Audit trail</CardTitle></CardHeader>
      <CardContent>
        {isLoading ? <Skeleton className="h-40" /> : (
          <ol className="relative ml-2 border-l pl-5">
            {data?.map((e) => (
              <li key={e.id} className="mb-4 last:mb-0">
                <span className="absolute -left-1.5 mt-1.5 size-3 rounded-full border-2 border-card bg-muted-foreground/50" />
                <p className="text-sm"><span className="font-medium">{humanize(e.action)}</span> · {e.actor_name}</p>
                <p className="text-xs text-muted-foreground">{formatDate(e.created_at, true)}{summarize(e) && ` · ${summarize(e)}`}</p>
              </li>
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}

export function GlobalAuditLog() {
  const { data, isLoading, error } = useQuery({ queryKey: ["audit"], queryFn: () => api.audit(300) });
  if (error) return <p className="text-sm text-danger">{(error as Error).message}</p>;
  return (
    <Card>
      {isLoading ? <Skeleton className="m-4 h-64" /> : (
        <Table>
          <thead>
            <tr><Th>Time</Th><Th>Actor</Th><Th>Action</Th><Th>Entity</Th><Th>Details</Th></tr>
          </thead>
          <tbody>
            {data?.map((e) => (
              <tr key={e.id}>
                <Td className="whitespace-nowrap text-xs">{formatDate(e.created_at, true)}</Td>
                <Td className="whitespace-nowrap">{e.actor_name}</Td>
                <Td className="whitespace-nowrap">{humanize(e.action)}</Td>
                <Td className="text-xs">
                  {e.entity_type === "claim"
                    ? <a className="text-primary hover:underline" href={`/claims/${e.entity_id}`}>claim</a>
                    : e.entity_type}
                </Td>
                <Td className="max-w-md truncate text-xs text-muted-foreground" title={summarize(e)}>{summarize(e)}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Card>
  );
}
