import type { components } from "../../api/schema";

export type CredentialItem = components["schemas"]["CredentialItem"];

export const CREDENTIAL_STATUS_LABELS: Record<
  CredentialItem["status"],
  string
> = {
  pending: "Pending",
  verified: "Verified",
  failed: "Failed",
  needs_review: "Needs review",
  expired: "Expired",
  rejected: "Rejected",
};

/** `rn_license` → "Rn license": credential types are stored as slugs. */
export function credentialTypeLabel(type: string): string {
  const words = type.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function expiryText(days: number | null): string {
  if (days === null) return "—";
  if (days < 0) return `${String(-days)} days ago`;
  if (days === 0) return "Today";
  return `In ${String(days)} days`;
}

/** Credentials, soonest expiry first (the API's order). */
export function CredentialTable({ items }: { items: CredentialItem[] }) {
  if (items.length === 0) {
    return <p className="text-sm text-slate-600">No credentials on file.</p>;
  }
  return (
    <table className="w-full text-left text-sm">
      <thead>
        <tr className="border-b">
          <th className="py-2">Credential</th>
          <th>State</th>
          <th>Expires</th>
          <th>Time to expiry</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.credential_id} className="border-b">
            <td className="py-2">
              {credentialTypeLabel(item.credential_type)}
            </td>
            <td>{item.issuing_state ?? "—"}</td>
            <td>{item.expiry_date ?? "—"}</td>
            <td>{expiryText(item.days_to_expiry)}</td>
            <td>{CREDENTIAL_STATUS_LABELS[item.status]}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
