import type { ReactNode } from "react";

/** A plain full-page message: empty states, no access, not found, account states. */
export function Message({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="p-8">
      <h2 className="text-lg font-semibold">{title}</h2>
      {children && <div className="mt-2 text-slate-600">{children}</div>}
    </div>
  );
}

export function NoAccess() {
  return (
    <Message title="No access">You do not have access to this page.</Message>
  );
}

export function NotFound() {
  return <Message title="Page not found">This page does not exist.</Message>;
}
