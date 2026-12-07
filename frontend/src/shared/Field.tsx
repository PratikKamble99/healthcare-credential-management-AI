import type { ReactNode } from "react";

/** A labelled form control with its validation message (kept outside the label so the
 * control's accessible name stays the label alone). */
export function Field({
  label,
  error,
  children,
}: {
  label: string;
  error?: string | undefined;
  children: ReactNode;
}) {
  return (
    <div className="text-sm">
      <label className="block">
        {label}
        <span className="mt-1 block">{children}</span>
      </label>
      {error && <p className="mt-1 text-red-700">{error}</p>}
    </div>
  );
}

export const INPUT_CLASS =
  "w-full max-w-md rounded border border-slate-300 px-2 py-1";
