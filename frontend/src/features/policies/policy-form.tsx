"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, FilePlus2, Info, Lock, Search, Sparkles, UserRound, X } from "lucide-react";
import Link from "next/link";
import * as React from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";

import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  FormField,
  Input,
  Select,
  Textarea,
} from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { useCreatePolicy, useCustomers } from "@/hooks/use-customers";
import { useDebounced } from "@/hooks/use-debounced";
import { CATEGORIES } from "@/lib/constants";
import { POLICY_PREFIX, termFieldsFor } from "@/lib/policy-terms";
import { policyFormSchema, toPolicyPayload, type PolicyFormValues } from "@/lib/schemas";
import { formatDate, formatMoney } from "@/lib/utils";
import { api } from "@/services/api";
import type { CustomerListItem, InsuranceCategory, Policy } from "@/types";

const iso = (d: Date) => d.toISOString().slice(0, 10);

function defaults(): PolicyFormValues {
  const start = new Date();
  const end = new Date(start);
  end.setFullYear(end.getFullYear() + 1);
  end.setDate(end.getDate() - 1);
  return {
    category: "health", policy_number: "", product_name: "", customer_id: "", holder_name: "", holder_dob: "",
    sum_insured: "", deductible: "0", currency: "INR", start_date: iso(start), end_date: iso(end),
    is_active: true, premium_paid: true, terms: {},
  };
}

/** Next free number for PREFIX-YEAR-NNNN, based on existing policies. A suggestion only. */
async function suggestNumber(category: InsuranceCategory): Promise<string> {
  const base = `${POLICY_PREFIX[category]}-${new Date().getFullYear()}-`;
  const existing = await api.policies(base);
  const max = existing
    .map((p) => p.policy_number.toUpperCase())
    .filter((n) => n.startsWith(base))
    .map((n) => Number(n.slice(base.length)))
    .filter((n) => Number.isInteger(n))
    .reduce((a, b) => Math.max(a, b), 0);
  return `${base}${String(max + 1).padStart(4, "0")}`;
}

function CustomerPicker({ selected, onSelect, onClear }: {
  selected: CustomerListItem | null;
  onSelect: (c: CustomerListItem) => void;
  onClear: () => void;
}) {
  const [q, setQ] = React.useState("");
  const debounced = useDebounced(q.trim(), 300);
  const customers = useCustomers(debounced);
  const { can } = useSession();

  if (!can("customer:read")) return null;
  if (selected) {
    return (
      <div className="flex items-center justify-between gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm">
        <span className="inline-flex items-center gap-2">
          <UserRound className="size-4 text-muted-foreground" />
          <span className="font-medium">{selected.full_name}</span>
          <span className="text-xs text-muted-foreground">
            {selected.customer_number}{selected.date_of_birth ? ` · born ${formatDate(selected.date_of_birth)}` : ""}
          </span>
        </span>
        <Button type="button" size="sm" variant="ghost" onClick={onClear} aria-label="Remove linked customer">
          <X />
        </Button>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-2">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
        <Input className="pl-8" placeholder="Search customers by name, number, email or phone" value={q}
               onChange={(e) => setQ(e.target.value)} aria-label="Search customers" />
      </div>
      {debounced.length >= 2 && (
        <ul className="max-h-48 overflow-y-auto rounded-md border text-sm" role="listbox" aria-label="Matching customers">
          {customers.data?.items.length ? (
            customers.data.items.map((c) => (
              <li key={c.id}>
                <button type="button" role="option" aria-selected={false}
                        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left hover:bg-muted"
                        onClick={() => { onSelect(c); setQ(""); }}>
                  <span>{c.full_name}</span>
                  <span className="text-xs text-muted-foreground">{c.customer_number}</span>
                </button>
              </li>
            ))
          ) : (
            <li className="px-3 py-2 text-xs text-muted-foreground">{customers.isFetching ? "Searching…" : "No matching customers"}</li>
          )}
        </ul>
      )}
    </div>
  );
}

function CreatedPanel({ policy, onAnother }: { policy: Policy; onAnother: () => void }) {
  const { can } = useSession();
  const claimHref = `/claims/new?policy=${encodeURIComponent(policy.policy_number)}&category=${policy.category}`;
  return (
    <Card className="max-w-2xl">
      <CardContent className="flex flex-col items-start gap-4 p-6">
        <div className="flex items-center gap-2 text-success">
          <CheckCircle2 className="size-5" />
          <p className="text-base font-semibold">Policy {policy.policy_number} created</p>
        </div>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
          <dt className="text-muted-foreground">Holder</dt><dd>{policy.holder_name}</dd>
          <dt className="text-muted-foreground">Product</dt><dd>{policy.product_name}</dd>
          <dt className="text-muted-foreground">Sum insured</dt><dd className="tabular">{formatMoney(policy.sum_insured)}</dd>
          <dt className="text-muted-foreground">Cover</dt><dd>{formatDate(policy.start_date)} – {formatDate(policy.end_date)}</dd>
        </dl>
        <div className="flex flex-wrap gap-2">
          {can("claim:write") && (
            <Button asChild><Link href={claimHref}><FilePlus2 />Register a claim on this policy</Link></Button>
          )}
          <Button type="button" variant="outline" onClick={onAnother}>Create another policy</Button>
          <Button variant="ghost" asChild><Link href="/policies">View all policies</Link></Button>
        </div>
      </CardContent>
    </Card>
  );
}

export function PolicyForm() {
  const { can, user } = useSession();
  const create = useCreatePolicy();
  const [created, setCreated] = React.useState<Policy | null>(null);
  const [customer, setCustomer] = React.useState<CustomerListItem | null>(null);
  const [suggesting, setSuggesting] = React.useState(false);

  const form = useForm<PolicyFormValues>({ resolver: zodResolver(policyFormSchema), defaultValues: defaults() });
  const { register, handleSubmit, formState, setValue, getValues, control, reset } = form;
  const errors = formState.errors;
  const values = useWatch({ control }) as PolicyFormValues;
  const category = values.category;

  const number = useDebounced((values.policy_number ?? "").trim().toUpperCase(), 400);
  const duplicate = useQuery({
    queryKey: ["policy-lookup", number],
    queryFn: () => api.policies(number),
    enabled: number.length >= 3,
    select: (list) => list.some((p) => p.policy_number.toUpperCase() === number),
  });

  if (user && !can("policy:manage")) {
    return (
      <Card>
        <EmptyState icon={Lock} title="You don't have permission to create policies">
          Policy administration needs the policy:manage permission (claims officers, analysts and admins).
        </EmptyState>
      </Card>
    );
  }
  if (created) {
    return <CreatedPanel policy={created} onAnother={() => { setCreated(null); setCustomer(null); reset(defaults()); }} />;
  }

  const pickCustomer = (c: CustomerListItem) => {
    setCustomer(c);
    setValue("customer_id", c.id);
    if (!getValues("holder_name").trim()) setValue("holder_name", c.full_name, { shouldValidate: true });
    if (!getValues("holder_dob") && c.date_of_birth) setValue("holder_dob", c.date_of_birth);
  };

  const suggest = async () => {
    setSuggesting(true);
    try {
      setValue("policy_number", await suggestNumber(category), { shouldValidate: true });
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setSuggesting(false);
    }
  };

  const onSubmit = (v: PolicyFormValues) => {
    if (duplicate.data) return;
    create.mutate(toPolicyPayload(v), {
      onSuccess: (p) => { toast.success(`Policy ${p.policy_number} created`); setCreated(p); },
      onError: (e: Error) => toast.error(e.message),
    });
  };

  const fields = termFieldsFor(category);
  const preview = (() => {
    const parsed = policyFormSchema.safeParse(values);
    return parsed.success ? toPolicyPayload(parsed.data).terms : null;
  })();

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="grid gap-4 lg:grid-cols-3" noValidate>
      <div className="flex flex-col gap-4 lg:col-span-2">
        <Card>
          <CardHeader>
            <CardTitle>Policy</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <FormField label="Insurance category" htmlFor="category" error={errors.category?.message}>
              <Select id="category" {...register("category")}>
                {CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
              </Select>
            </FormField>
            <FormField label="Policy number" htmlFor="policy_number"
                       error={errors.policy_number?.message ?? (duplicate.data ? `Policy ${number} already exists` : undefined)}
                       hint="Stored in upper case. Must be unique.">
              <div className="flex gap-2">
                <Input id="policy_number" placeholder={`${POLICY_PREFIX[category]}-${new Date().getFullYear()}-0001`}
                       aria-invalid={!!errors.policy_number || !!duplicate.data} {...register("policy_number")} />
                <Button type="button" variant="outline" onClick={suggest} loading={suggesting} title="Suggest the next free number">
                  <Sparkles />Suggest
                </Button>
              </div>
            </FormField>
            <FormField label="Product name" htmlFor="product_name" error={errors.product_name?.message}>
              <Input id="product_name" placeholder="CarePlus Individual" aria-invalid={!!errors.product_name} {...register("product_name")} />
            </FormField>
            <FormField label="Currency" htmlFor="currency" error={errors.currency?.message}>
              <Select id="currency" {...register("currency")}>
                <option value="INR">INR</option>
              </Select>
            </FormField>
            <FormField label="Sum insured" htmlFor="sum_insured" error={errors.sum_insured?.message}>
              <Input id="sum_insured" type="number" min="0" step="0.01" inputMode="decimal" aria-invalid={!!errors.sum_insured} {...register("sum_insured")} />
            </FormField>
            <FormField label="Deductible" htmlFor="deductible" error={errors.deductible?.message}>
              <Input id="deductible" type="number" min="0" step="0.01" inputMode="decimal" aria-invalid={!!errors.deductible} {...register("deductible")} />
            </FormField>
            <FormField label="Cover start" htmlFor="start_date" error={errors.start_date?.message}>
              <Input id="start_date" type="date" aria-invalid={!!errors.start_date} {...register("start_date")} />
            </FormField>
            <FormField label="Cover end" htmlFor="end_date" error={errors.end_date?.message}>
              <Input id="end_date" type="date" aria-invalid={!!errors.end_date} {...register("end_date")} />
            </FormField>
            <div className="flex flex-wrap gap-6 sm:col-span-2">
              <label className="inline-flex items-center gap-2 text-sm">
                <input type="checkbox" className="size-4 accent-primary" {...register("is_active")} />Policy is active
              </label>
              <label className="inline-flex items-center gap-2 text-sm">
                <input type="checkbox" className="size-4 accent-primary" {...register("premium_paid")} />Premium paid
              </label>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Policy holder</CardTitle>
            <CardDescription>Linking a customer lets identity checks compare claim documents with the customer record.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <CustomerPicker selected={customer} onSelect={pickCustomer}
                              onClear={() => { setCustomer(null); setValue("customer_id", ""); }} />
            </div>
            <FormField label="Holder name (as on the policy)" htmlFor="holder_name" error={errors.holder_name?.message}>
              <Input id="holder_name" aria-invalid={!!errors.holder_name} {...register("holder_name")} />
            </FormField>
            <FormField label="Holder date of birth" htmlFor="holder_dob" error={errors.holder_dob?.message}>
              <Input id="holder_dob" type="date" max={iso(new Date())} aria-invalid={!!errors.holder_dob} {...register("holder_dob")} />
            </FormField>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Policy terms</CardTitle>
            <CardDescription>
              Conditions the policy engine checks on every claim. Leave a field empty if the policy has no such condition.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            {fields.map((f) => {
              const id = `terms.${f.key}`;
              const err = (errors.terms as Record<string, { message?: string }> | undefined)?.[f.key]?.message;
              const multiline = f.kind === "list" || f.kind === "waiting_map";
              return (
                <FormField key={`${category}-${f.key}`} label={f.label} htmlFor={id} error={err} hint={f.hint || undefined}
                           className={multiline || f.kind === "text" ? "sm:col-span-2" : undefined}>
                  {multiline ? (
                    <Textarea id={id} rows={3} placeholder={f.placeholder} aria-invalid={!!err} {...register(`terms.${f.key}`)} />
                  ) : (
                    <Input id={id} type={f.kind === "date" ? "date" : f.kind === "text" ? "text" : "number"}
                           min={f.kind === "days" || f.kind === "percent" ? 0 : undefined}
                           max={f.kind === "percent" ? 100 : undefined}
                           placeholder={f.placeholder} aria-invalid={!!err} {...register(`terms.${f.key}`)} />
                  )}
                </FormField>
              );
            })}
          </CardContent>
        </Card>

        <div className="flex gap-2">
          <Button type="submit" loading={create.isPending} disabled={!!duplicate.data}>Create policy</Button>
          <Button type="button" variant="outline" asChild><Link href="/policies">Cancel</Link></Button>
        </div>
      </div>

      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle>Summary</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
              <dt className="text-muted-foreground">Number</dt><dd className="break-all">{(values.policy_number || "—").toUpperCase()}</dd>
              <dt className="text-muted-foreground">Holder</dt><dd>{values.holder_name || "—"}</dd>
              <dt className="text-muted-foreground">Customer</dt><dd>{customer ? customer.customer_number : "Not linked"}</dd>
              <dt className="text-muted-foreground">Sum insured</dt>
              <dd className="tabular">{Number(values.sum_insured) > 0 ? formatMoney(values.sum_insured) : "—"}</dd>
              <dt className="text-muted-foreground">Cover</dt>
              <dd>{values.start_date && values.end_date ? `${formatDate(values.start_date)} – ${formatDate(values.end_date)}` : "—"}</dd>
            </dl>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Terms sent to the policy engine</CardTitle>
          </CardHeader>
          <CardContent>
            <pre className="max-h-64 overflow-auto rounded bg-muted p-3 text-xs">
              {preview ? JSON.stringify(preview, null, 2) : "Fix the highlighted fields to see the terms."}
            </pre>
          </CardContent>
        </Card>
        <div className="flex gap-2 rounded-lg border bg-info-soft p-4 text-xs leading-relaxed text-info">
          <Info className="mt-0.5 size-4 shrink-0" />
          Policy creation is recorded in the audit log. After creating the policy you can register a claim on it straight away.
        </div>
      </div>
    </form>
  );
}
