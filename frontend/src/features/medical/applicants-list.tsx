"use client";

import { Plus, Search, Users } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import {
  Badge,
  Button,
  Card,
  Dialog,
  DialogContent,
  DialogTrigger,
  EmptyState,
  FormField,
  Input,
  Select,
  Skeleton,
  Table,
  Td,
  Th,
} from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { useDebounced } from "@/hooks/use-debounced";
import { useApplicants, useProducts, useRegisterApplicant } from "@/hooks/use-medical";
import { APPLICATION_STATUS } from "@/lib/medical";
import { formatDate } from "@/lib/utils";

function RegisterApplicantDialog() {
  const router = useRouter();
  const products = useProducts();
  const register = useRegisterApplicant();
  const [open, setOpen] = React.useState(false);
  const [f, setF] = React.useState({ full_name: "", date_of_birth: "", gender: "", product_code: "", policy_number: "" });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const product = f.product_code || products.data?.[0]?.code || "";
  const nameError = f.full_name.trim() && f.full_name.trim().length < 2 ? "Enter the full name" : undefined;

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (f.full_name.trim().length < 2 || !product) return;
    register.mutate(
      {
        customer: { full_name: f.full_name.trim(), date_of_birth: f.date_of_birth || null, gender: f.gender || null },
        product_code: product,
        policy_number: f.policy_number.trim() || null,
      },
      {
        onSuccess: (a) => { toast.success(`Applicant registered as ${a.reference}`); setOpen(false); router.push(`/applicants/${a.id}`); },
        onError: (err: Error) => toast.error(err.message),
      },
    );
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button><Plus />Register applicant</Button>
      </DialogTrigger>
      <DialogContent title="Register applicant" description="Creates the customer record and an application for the selected product.">
        <form onSubmit={submit} className="grid gap-4" noValidate>
          <FormField label="Full name" htmlFor="ap_name" error={nameError}>
            <Input id="ap_name" value={f.full_name} onChange={set("full_name")} autoFocus />
          </FormField>
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="Date of birth" htmlFor="ap_dob">
              <Input id="ap_dob" type="date" max={new Date().toISOString().slice(0, 10)} value={f.date_of_birth} onChange={set("date_of_birth")} />
            </FormField>
            <FormField label="Gender" htmlFor="ap_gender">
              <Select id="ap_gender" value={f.gender} onChange={set("gender")}>
                <option value="">Not stated</option>
                <option value="female">Female</option>
                <option value="male">Male</option>
                <option value="other">Other</option>
                <option value="undisclosed">Prefer not to say</option>
              </Select>
            </FormField>
          </div>
          <FormField label="Insurance product" htmlFor="ap_product">
            <Select id="ap_product" value={product} onChange={set("product_code")}>
              {products.data?.map((p) => <option key={p.id} value={p.code}>{p.name}</option>)}
            </Select>
          </FormField>
          <FormField label="Policy number (optional)" htmlFor="ap_policy" hint="Only if the application relates to an existing policy.">
            <Input id="ap_policy" value={f.policy_number} onChange={set("policy_number")} />
          </FormField>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button type="submit" loading={register.isPending} disabled={f.full_name.trim().length < 2 || !product}>Register</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ApplicantsList() {
  const { can } = useSession();
  const [q, setQ] = React.useState("");
  const [page, setPage] = React.useState(1);
  const debounced = useDebounced(q.trim(), 300);
  const list = useApplicants(debounced, page);
  const pages = list.data ? Math.max(1, Math.ceil(list.data.total / list.data.page_size)) : 1;

  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 border-b p-4">
        <div className="relative min-w-56 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
          <Input className="pl-8" placeholder="Search by reference, name, customer number or policy" value={q}
                 onChange={(e) => { setQ(e.target.value); setPage(1); }} aria-label="Search applicants" />
        </div>
        {can("customer:write") && <RegisterApplicantDialog />}
      </div>
      {list.isLoading ? (
        <div className="flex flex-col gap-2 p-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-9" />)}</div>
      ) : list.isError ? (
        <EmptyState icon={Users} title="Applicants could not be loaded">{(list.error as Error).message}</EmptyState>
      ) : !list.data?.items.length ? (
        <EmptyState icon={Users} title="No applicants yet">Register an applicant to upload a medical examination report.</EmptyState>
      ) : (
        <Table>
          <thead>
            <tr><Th>Reference</Th><Th>Applicant</Th><Th>Product</Th><Th>Documents</Th><Th>Status</Th><Th>Registered</Th><Th>Latest assessment</Th></tr>
          </thead>
          <tbody>
            {list.data.items.map((a) => (
              <tr key={a.id} className="hover:bg-muted/40">
                <Td className="font-medium"><Link className="text-primary hover:underline" href={`/applicants/${a.id}`}>{a.reference}</Link></Td>
                <Td>{a.customer.full_name}<span className="ml-1 text-xs text-muted-foreground">{a.customer.customer_number}</span></Td>
                <Td>{a.product.name}</Td>
                <Td className="tabular">{a.document_count}</Td>
                <Td><Badge tone={APPLICATION_STATUS[a.status].tone}>{APPLICATION_STATUS[a.status].label}</Badge></Td>
                <Td>{formatDate(a.created_at)}</Td>
                <Td>
                  {a.latest_assessment ? (
                    can("medical:read") ? (
                      <Link className="text-primary hover:underline" href={`/medical/assessments/${a.latest_assessment.id}`}>
                        Version {a.latest_assessment.version}
                      </Link>
                    ) : `Version ${a.latest_assessment.version}`
                  ) : <span className="text-muted-foreground">—</span>}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 border-t p-3 text-xs">
          <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span>Page {page} of {pages}</span>
          <Button size="sm" variant="outline" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </Card>
  );
}
