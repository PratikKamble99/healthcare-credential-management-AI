import { ROLE_LABELS, type Role } from "../account/useMe";
import type { UserStatus } from "./api/users";

export const STATUS_LABELS: Record<UserStatus, string> = {
  invited: "Invited",
  active: "Active",
  expired: "Invite expired",
  deactivated: "Deactivated",
};

export const HISTORY_LABELS: Record<string, string> = {
  "user.invite": "Invited",
  "user.change_role": "Role changed",
  "user.link_employee": "Employee link changed",
  "user.update": "Details changed",
  "user.deactivate": "Deactivated",
  "user.reactivate": "Reactivated",
  "user.resend_invite": "Invite resent",
};

/** Messages for the user administration error codes (AUTH.md §1.4, API_SPEC.md §9). */
export const ADMIN_ERRORS: Record<string, string> = {
  duplicate: "A user with this email already exists.",
  employee_already_linked: "That employee is already linked to another user.",
  self_change_not_allowed:
    "You cannot change your own role or deactivate yourself.",
  last_admin: "This is the last active Admin. Add another Admin first.",
  wrong_status: "This user's status has changed. Reload the page.",
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A history value in words: role and status names, and "An employee" for an employee ID
 * (Admins never see employee details beyond the directory). */
export function historyValue(value: string | null): string {
  if (value === null) return "—";
  if (Object.hasOwn(ROLE_LABELS, value)) return ROLE_LABELS[value as Role];
  if (Object.hasOwn(STATUS_LABELS, value))
    return STATUS_LABELS[value as UserStatus];
  return UUID.test(value) ? "An employee" : value;
}

export function formatDateTime(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "—";
}
