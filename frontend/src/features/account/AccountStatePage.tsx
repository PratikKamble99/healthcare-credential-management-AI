import { useParams } from "react-router";

import { useAuth } from "../../auth/context";
import { Message, NotFound } from "../../shared/Message";

/** Pages for a valid sign-in the API refuses (AUTH.md Â§1.3â€“1.4), keyed by the error code. */
export const ACCOUNT_STATES: Record<string, { title: string; text: string }> = {
  user_not_registered: {
    title: "Account not found",
    text: "You signed in, but no account exists for you here. Ask your administrator to add you.",
  },
  invite_expired: {
    title: "Invitation expired",
    text: "Your invitation has expired. Ask your administrator to send a new one.",
  },
  user_deactivated: {
    title: "Account deactivated",
    text: "Your account has been deactivated. Contact your administrator if this is a mistake.",
  },
  email_not_verified: {
    title: "Email not verified",
    text: "Verify your email address with your sign-in provider, then sign in again.",
  },
  mfa_required: {
    title: "Two-step sign-in required",
    text: "This account needs a second sign-in step. Sign out, then sign in again using your authenticator code.",
  },
};

export function AccountStatePage() {
  const { state = "" } = useParams();
  const auth = useAuth();
  const page = Object.hasOwn(ACCOUNT_STATES, state)
    ? ACCOUNT_STATES[state]
    : undefined;
  if (!page) return <NotFound />;
  return (
    <Message title={page.title}>
      <p>{page.text}</p>
      <button
        type="button"
        onClick={() => void auth.signOut()}
        className="mt-4 rounded bg-slate-800 px-3 py-1.5 text-white"
      >
        Sign out
      </button>
    </Message>
  );
}
