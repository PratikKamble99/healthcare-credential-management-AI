import {
  InMemoryWebStorage,
  UserManager,
  WebStorageStateStore,
} from "oidc-client-ts";

export const CALLBACK_PATH = "/auth/callback";

function required(name: string, value: string | undefined): string {
  if (!value) throw new Error(`${name} is not set (see .env.example)`);
  return value;
}

/** Authorization code flow with PKCE (AUTH.md §1.1). Tokens stay in memory only, never in
 * localStorage; a reload signs in again through the identity provider's own session. Only
 * the short-lived PKCE state of a sign-in in progress uses sessionStorage (the default). */
export function createUserManager(): UserManager {
  const origin = window.location.origin;
  return new UserManager({
    authority: required(
      "VITE_OIDC_ISSUER_URL",
      import.meta.env.VITE_OIDC_ISSUER_URL,
    ),
    client_id: required(
      "VITE_OIDC_CLIENT_ID",
      import.meta.env.VITE_OIDC_CLIENT_ID,
    ),
    redirect_uri: origin + CALLBACK_PATH,
    post_logout_redirect_uri: origin + "/",
    response_type: "code",
    scope: "openid profile email",
    userStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
    automaticSilentRenew: true,
  });
}

/** Where to go back to after sign-in: same-origin paths only (no open redirect). */
export function safeReturnPath(value: unknown): string {
  if (
    typeof value !== "string" ||
    !value.startsWith("/") ||
    value.startsWith("//")
  ) {
    return "/";
  }
  return value.startsWith(CALLBACK_PATH) ? "/" : value;
}
