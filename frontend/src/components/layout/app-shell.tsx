"use client";

import { useQuery } from "@tanstack/react-query";
import { ClipboardList, FilePlus2, FileText, History, LayoutDashboard, LogOut, ShieldCheck, Stethoscope } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import * as React from "react";

import { Select } from "@/components/ui/primitives";
import { useSession } from "@/features/auth/session";
import { humanize } from "@/lib/utils";
import { api } from "@/services/api";
import { AUTH_MODE, getMsal } from "@/services/auth";

const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, perm: "claim:read" },
  { href: "/claims", label: "Claims", icon: ClipboardList, perm: "claim:read" },
  { href: "/claims/new", label: "New claim", icon: FilePlus2, perm: "claim:write" },
  { href: "/policies", label: "Policies", icon: FileText, perm: "claim:read" },
  { href: "/applicants", label: "Applicants", icon: Stethoscope, perm: "customer:read" },
  { href: "/audit", label: "Audit log", icon: History, perm: "audit:read" },
];

function DevUserSwitcher() {
  const { user, switchDevUser } = useSession();
  const users = useQuery({ queryKey: ["dev-users"], queryFn: api.devUsers, staleTime: Infinity });
  if (!users.data) return null;
  return (
    <div className="flex items-center gap-2">
      <span className="hidden text-xs text-muted-foreground sm:inline">Acting as</span>
      <Select
        aria-label="Switch development user"
        className="h-8 w-56 text-xs"
        value={user?.email}
        onChange={(e) => switchDevUser(e.target.value)}
      >
        {users.data.map((u) => (
          <option key={u.id} value={u.email}>
            {u.display_name} — {humanize(u.role)}
          </option>
        ))}
      </Select>
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, can } = useSession();
  const active = (href: string) =>
    href === "/" ? pathname === "/" : href === "/claims" ? pathname.startsWith("/claims") && pathname !== "/claims/new"
      : href === "/policies" ? pathname.startsWith("/policies")
      : href === "/applicants" ? pathname.startsWith("/applicants") || pathname.startsWith("/medical") : pathname === href;

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r bg-card md:flex">
        <div className="flex items-center gap-2 px-5 py-5">
          <ShieldCheck className="size-6 text-primary" />
          <div>
            <p className="text-sm font-semibold leading-tight">InsureVerify AI</p>
            <p className="text-[11px] text-muted-foreground">Claim verification</p>
          </div>
        </div>
        <nav className="flex flex-col gap-0.5 px-3">
          {NAV.filter((n) => can(n.perm)).map((n) => (
            <Link
              key={n.href}
              href={n.href}
              className={`flex items-center gap-2.5 rounded-md px-3 py-2 text-sm ${
                active(n.href) ? "bg-accent font-medium text-primary" : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <n.icon className="size-4" />
              {n.label}
            </Link>
          ))}
        </nav>
        <div className="mt-auto border-t p-4 text-[11px] leading-relaxed text-muted-foreground">
          AI assessments are advisory. Final approval or rejection is made by an authorised claims officer.
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-4 border-b bg-card/90 px-4 backdrop-blur md:px-8">
          <nav className="flex gap-3 md:hidden">
            {NAV.filter((n) => can(n.perm)).map((n) => (
              <Link key={n.href} href={n.href} aria-label={n.label} className={active(n.href) ? "text-primary" : "text-muted-foreground"}>
                <n.icon className="size-5" />
              </Link>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-4">
            {AUTH_MODE === "dev" ? (
              <DevUserSwitcher />
            ) : (
              <>
                <div className="text-right">
                  <p className="text-sm font-medium leading-tight">{user?.display_name}</p>
                  <p className="text-[11px] text-muted-foreground">{humanize(user?.role)}</p>
                </div>
                <button aria-label="Sign out" className="text-muted-foreground hover:text-foreground" onClick={() => getMsal().logoutRedirect()}>
                  <LogOut className="size-4" />
                </button>
              </>
            )}
          </div>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 md:px-8">{children}</main>
      </div>
    </div>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <div className="mt-1 text-sm text-muted-foreground">{description}</div>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}
