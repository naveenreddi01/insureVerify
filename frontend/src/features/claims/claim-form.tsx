"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Info } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";

import { useSession } from "@/features/auth/session";
import { Button, Card, CardContent, CardDescription, CardHeader, CardTitle, FormField, Input, Select, Textarea } from "@/components/ui/primitives";
import { useDebounced } from "@/hooks/use-debounced";
import { CATEGORIES, CATEGORY_FIELDS } from "@/lib/constants";
import { claimFormSchema, toClaimPayload, type ClaimFormValues } from "@/lib/schemas";
import { formatDate, formatMoney } from "@/lib/utils";
import { api } from "@/services/api";
import type { ClaimDetail, InsuranceCategory } from "@/types";

interface Prefill {
  policy_number?: string;
  category?: InsuranceCategory;
}

function defaults(claim?: ClaimDetail, prefill?: Prefill): ClaimFormValues {
  return {
    category: claim?.category ?? prefill?.category ?? "health",
    policy_number: claim?.policy_number ?? prefill?.policy_number ?? "",
    claimant_name: claim?.claimant_name ?? "",
    claimant_email: claim?.claimant_email ?? "",
    claimant_phone: claim?.claimant_phone ?? "",
    incident_date: claim?.incident_date ?? "",
    claim_amount: claim?.claim_amount ?? "",
    currency: claim?.currency ?? "INR",
    description: claim?.description ?? "",
    details: Object.fromEntries(Object.entries(claim?.details ?? {}).map(([k, v]) => [k, String(v)])),
  };
}

export function ClaimForm({ claim, prefill }: { claim?: ClaimDetail; prefill?: Prefill }) {
  const router = useRouter();
  const qc = useQueryClient();
  const { can } = useSession();
  const editing = !!claim;

  const form = useForm<ClaimFormValues>({ resolver: zodResolver(claimFormSchema), defaultValues: defaults(claim, prefill) });
  const { register, handleSubmit, formState, setValue, control } = form;
  const errors = formState.errors;
  const category = useWatch({ control, name: "category" }) as InsuranceCategory;
  const policyNumber = useWatch({ control, name: "policy_number" });
  const debouncedPolicy = useDebounced(policyNumber.trim(), 400);

  const policyLookup = useQuery({
    queryKey: ["policy-lookup", debouncedPolicy],
    queryFn: () => api.policies(debouncedPolicy),
    enabled: debouncedPolicy.length >= 3,
  });
  const policy = policyLookup.data?.find((p) => p.policy_number.toUpperCase() === debouncedPolicy.toUpperCase());

  const save = useMutation({
    mutationFn: (values: ClaimFormValues) => {
      const payload = toClaimPayload(values);
      if (editing) {
        const { category: _c, currency: _cur, ...rest } = payload;
        return api.updateClaim(claim.id, rest);
      }
      return api.createClaim(payload);
    },
    onSuccess: (c) => {
      qc.invalidateQueries({ queryKey: ["claims"] });
      qc.invalidateQueries({ queryKey: ["claim", c.id] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast.success(editing ? "Claim updated" : `Claim ${c.claim_number} created`);
      router.push(`/claims/${c.id}`);
    },
    onError: (e: Error) => toast.error(e.message),
  });

  return (
    <form onSubmit={handleSubmit((v) => save.mutate(v))} className="grid gap-4 lg:grid-cols-3" noValidate>
      <div className="flex flex-col gap-4 lg:col-span-2">
        <Card>
          <CardHeader>
            <CardTitle>Policy & claimant</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <FormField label="Insurance category" htmlFor="category" error={errors.category?.message}>
              <Select id="category" disabled={editing} {...register("category")}>
                {CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value}>{c.label}</option>
                ))}
              </Select>
            </FormField>
            <FormField label="Policy number" htmlFor="policy_number" error={errors.policy_number?.message}
                       hint={debouncedPolicy.length >= 3 && !policyLookup.isFetching && !policy ? "Policy not found — the claim can still be registered, but coverage cannot be verified." : undefined}>
              <Input id="policy_number" placeholder="HLT-2026-0001" aria-invalid={!!errors.policy_number} {...register("policy_number")} />
            </FormField>
            <FormField label="Claimant name" htmlFor="claimant_name" error={errors.claimant_name?.message}>
              <Input id="claimant_name" aria-invalid={!!errors.claimant_name} {...register("claimant_name")} />
            </FormField>
            <FormField label="Claimant email" htmlFor="claimant_email" error={errors.claimant_email?.message}>
              <Input id="claimant_email" type="email" aria-invalid={!!errors.claimant_email} {...register("claimant_email")} />
            </FormField>
            <FormField label="Claimant phone" htmlFor="claimant_phone" error={errors.claimant_phone?.message}>
              <Input id="claimant_phone" aria-invalid={!!errors.claimant_phone} {...register("claimant_phone")} />
            </FormField>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Incident</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <FormField label="Incident date" htmlFor="incident_date" error={errors.incident_date?.message}>
              <Input id="incident_date" type="date" max={new Date().toISOString().slice(0, 10)} aria-invalid={!!errors.incident_date} {...register("incident_date")} />
            </FormField>
            <FormField label="Claim amount (INR)" htmlFor="claim_amount" error={errors.claim_amount?.message}>
              <Input id="claim_amount" type="number" min="0" step="0.01" inputMode="decimal" aria-invalid={!!errors.claim_amount} {...register("claim_amount")} />
            </FormField>
            {CATEGORY_FIELDS[category].map((f) => (
              <FormField key={f.name} label={f.label} htmlFor={`details.${f.name}`}>
                <Input id={`details.${f.name}`} placeholder={f.placeholder} {...register(`details.${f.name}`)} />
              </FormField>
            ))}
            <FormField label="Description" htmlFor="description" className="sm:col-span-2" error={errors.description?.message}
                       hint="What happened? Mention the cause (e.g. accident, illness, theft, fire) — it determines which documents are required.">
              <Textarea id="description" rows={4} {...register("description")} />
            </FormField>
          </CardContent>
        </Card>

        <div className="flex gap-2">
          <Button type="submit" loading={save.isPending}>{editing ? "Save changes" : "Register claim"}</Button>
          <Button type="button" variant="outline" asChild>
            <Link href={editing ? `/claims/${claim.id}` : "/claims"}>Cancel</Link>
          </Button>
        </div>
      </div>

      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle>Policy on record</CardTitle>
            <CardDescription>Looked up from the policy administration data</CardDescription>
          </CardHeader>
          <CardContent>
            {policy ? (
              <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Holder</dt><dd>{policy.holder_name}</dd>
                <dt className="text-muted-foreground">Product</dt><dd>{policy.product_name}</dd>
                <dt className="text-muted-foreground">Sum insured</dt><dd className="tabular">{formatMoney(policy.sum_insured)}</dd>
                <dt className="text-muted-foreground">Cover</dt><dd>{formatDate(policy.start_date)} – {formatDate(policy.end_date)}</dd>
                <dt className="text-muted-foreground">Status</dt>
                <dd className="inline-flex items-center gap-1">
                  <CheckCircle2 className="size-3.5 text-success" />{policy.is_active ? "Active" : "Inactive"}
                </dd>
                {policy.category !== category && !editing && (
                  <dd className="col-span-2 rounded bg-warning-soft p-2 text-xs text-warning">
                    This is a {policy.category} policy.{" "}
                    <button type="button" className="underline" onClick={() => setValue("category", policy.category)}>Switch category</button>
                  </dd>
                )}
              </dl>
            ) : debouncedPolicy.length >= 3 && !policyLookup.isFetching ? (
              <div className="flex flex-col gap-2 text-sm">
                <p className="text-muted-foreground">No policy {debouncedPolicy.toUpperCase()} on record.</p>
                {can("policy:manage") && !editing && (
                  <Link className="text-primary underline-offset-4 hover:underline" href="/policies/new">Create a new policy</Link>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">Enter a policy number to see coverage details.</p>
            )}
          </CardContent>
        </Card>
        <div className="flex gap-2 rounded-lg border bg-info-soft p-4 text-xs leading-relaxed text-info">
          <Info className="mt-0.5 size-4 shrink-0" />
          After registering, upload the claim documents and run AI verification. The AI produces an advisory
          recommendation; an authorised claims officer makes the final decision.
        </div>
      </div>
    </form>
  );
}
