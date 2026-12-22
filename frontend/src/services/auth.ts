import { PublicClientApplication, InteractionRequiredAuthError, type AccountInfo } from "@azure/msal-browser";

export const AUTH_MODE = (process.env.NEXT_PUBLIC_AUTH_MODE ?? "dev") as "dev" | "entra";
const DEV_USER_KEY = "insureverify.devUser";

let msal: PublicClientApplication | null = null;

export function getMsal(): PublicClientApplication {
  if (!msal) {
    msal = new PublicClientApplication({
      auth: {
        clientId: process.env.NEXT_PUBLIC_ENTRA_CLIENT_ID ?? "",
        authority: `https://login.microsoftonline.com/${process.env.NEXT_PUBLIC_ENTRA_TENANT_ID ?? "common"}`,
        redirectUri: typeof window !== "undefined" ? window.location.origin : undefined,
      },
      cache: { cacheLocation: "sessionStorage" },
    });
  }
  return msal;
}

export const apiScopes = [process.env.NEXT_PUBLIC_ENTRA_API_SCOPE ?? ""].filter(Boolean);

export function getDevUser(): string {
  if (typeof window === "undefined") return "officer@insureverify.dev";
  return window.localStorage.getItem(DEV_USER_KEY) ?? "officer@insureverify.dev";
}

export function setDevUser(email: string) {
  window.localStorage.setItem(DEV_USER_KEY, email);
}

/** Headers to authenticate an API request in the current auth mode. */
export async function authHeaders(): Promise<Record<string, string>> {
  if (AUTH_MODE === "dev") return { "X-Dev-User": getDevUser() };
  const instance = getMsal();
  const account: AccountInfo | null = instance.getActiveAccount() ?? instance.getAllAccounts()[0] ?? null;
  if (!account) return {};
  try {
    const res = await instance.acquireTokenSilent({ scopes: apiScopes, account });
    return { Authorization: `Bearer ${res.accessToken}` };
  } catch (err) {
    if (err instanceof InteractionRequiredAuthError) {
      await instance.acquireTokenRedirect({ scopes: apiScopes, account });
    }
    throw err;
  }
}
