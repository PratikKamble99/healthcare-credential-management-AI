import { ApiError } from "../api/client";

const COMMON: Record<string, string> = {
  version_conflict:
    "Someone else changed this record. Reload the page and try again.",
  not_allowed: "You do not have access to do this.",
  not_found: "This record no longer exists.",
};

/** A user-facing sentence for a failed request: a screen's own messages first, then the
 * common ones, then a generic line. Never shows server text (it could hold PHI). */
export function errorMessage(
  error: unknown,
  messages: Record<string, string> = {},
): string {
  if (error instanceof ApiError) {
    const code = error.code ?? "";
    if (Object.hasOwn(messages, code)) return messages[code] ?? "";
    if (Object.hasOwn(COMMON, code)) return COMMON[code] ?? "";
    if (error.status === 422) return "Check the details and try again.";
  }
  return "Something went wrong. Please try again.";
}
