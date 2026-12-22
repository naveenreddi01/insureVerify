"use client";

import { MsalProvider, useIsAuthenticated, useMsal } from "@azure/msal-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import * as React from "react";

import { Button } from "@/components/ui/primitives";
import { api } from "@/services/api";
import { AUTH_MODE, apiScopes, getMsal, setDevUser } from "@/services/auth";
import type { User } from "@/types";

interface SessionValue {
  user: User | undefined;
  isLoading: boolean;
  can: (permission: string) => boolean;
  switchDevUser: (email: string) => void;
}

const SessionContext = React.createContext<SessionValue | null>(null);

export function useSession() {
  const ctx = React.useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}

function SessionInner({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const value = React.useMemo<SessionValue>(
    () => ({
      user: me.data,
      isLoading: me.isLoading,
      can: (p) => !!me.data?.permissions?.includes(p),
      switchDevUser: (email) => {
        setDevUser(email);
        qc.clear(); // permissions and allowed actions differ per user
      },
    }),
    [me.data, me.isLoading, qc],
  );

  if (me.isError) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6">
        <div className="max-w-md rounded-lg border bg-card p-6 text-center shadow-sm">
          <p className="font-semibold">Cannot reach the InsureVerify API</p>
          <p className="mt-2 text-sm text-muted-foreground">{(me.error as Error).message}</p>
          <p className="mt-2 text-xs text-muted-foreground">
            Check that the backend is running and NEXT_PUBLIC_API_URL is correct.
          </p>
          <Button className="mt-4" variant="outline" onClick={() => me.refetch()}>
            Retry
          </Button>
        </div>
      </div>
    );
  }
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

function EntraGate({ children }: { children: React.ReactNode }) {
  const isAuthenticated = useIsAuthenticated();
  const { instance, inProgress } = useMsal();
  if (!isAuthenticated) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6">
        <div className="max-w-sm rounded-lg border bg-card p-8 text-center shadow-sm">
          <ShieldCheck className="mx-auto size-10 text-primary" />
          <h1 className="mt-3 text-lg font-semibold">InsureVerify AI</h1>
          <p className="mt-1 text-sm text-muted-foreground">Sign in with your organisation account to continue.</p>
          <Button className="mt-5 w-full" loading={inProgress !== "none"} onClick={() => instance.loginRedirect({ scopes: apiScopes })}>
            Sign in with Microsoft
          </Button>
        </div>
      </div>
    );
  }
  return <SessionInner>{children}</SessionInner>;
}

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = React.useState(AUTH_MODE === "dev");
  React.useEffect(() => {
    if (AUTH_MODE !== "entra") return;
    const msal = getMsal();
    msal
      .initialize()
      .then(() => msal.handleRedirectPromise())
      .then((res) => {
        const account = res?.account ?? msal.getAllAccounts()[0];
        if (account) msal.setActiveAccount(account);
        setReady(true);
      });
  }, []);

  if (!ready) return null;
  if (AUTH_MODE === "entra") {
    return (
      <MsalProvider instance={getMsal()}>
        <EntraGate>{children}</EntraGate>
      </MsalProvider>
    );
  }
  return <SessionInner>{children}</SessionInner>;
}
