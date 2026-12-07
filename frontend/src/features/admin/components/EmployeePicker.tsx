import { useId, useState } from "react";

import { errorMessage } from "../../../shared/errorMessage";
import { type DirectoryEntry, useDirectory } from "../api/users";

/** Find an unlinked employee by name for a nurse account. Searches only on request: each
 * lookup is audited, and Admins see name, job role and department only. */
export function EmployeePicker({
  selected,
  onSelect,
}: {
  selected: DirectoryEntry | null;
  onSelect: (entry: DirectoryEntry) => void;
}) {
  const inputId = useId();
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const directory = useDirectory(q);
  const search = () => {
    setQ(draft.trim());
  };

  return (
    <fieldset className="rounded border border-slate-300 p-3">
      <legend className="px-1 text-sm font-medium">Employee</legend>
      {selected && (
        <p className="mb-2 text-sm">
          Selected: <strong>{selected.name}</strong> · {selected.job_role}
          {selected.department ? ` · ${selected.department}` : ""}
        </p>
      )}
      <label htmlFor={inputId} className="block text-sm">
        Search employees by name
      </label>
      <div className="mt-1 flex gap-2">
        <input
          id={inputId}
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault(); // search, do not submit the surrounding form
              search();
            }
          }}
          className="rounded border border-slate-300 px-2 py-1"
        />
        <button
          type="button"
          onClick={search}
          className="rounded border border-slate-400 px-3 py-1"
        >
          Search
        </button>
      </div>
      {directory.isFetching && <p role="status">Searching…</p>}
      {directory.isError && (
        <p role="alert" className="mt-2 text-red-700">
          {errorMessage(directory.error)}
        </p>
      )}
      {directory.data &&
        (directory.data.items.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">
            No unlinked employees match.
          </p>
        ) : (
          <ul className="mt-2 divide-y" aria-label="Matching employees">
            {directory.data.items.map((entry) => (
              <li
                key={entry.employee_id}
                className="flex items-center gap-3 py-1"
              >
                <span>
                  {entry.name} · {entry.job_role}
                  {entry.department ? ` · ${entry.department}` : ""}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    onSelect(entry);
                  }}
                  aria-label={`Select ${entry.name}`}
                  className="ml-auto text-sm underline"
                >
                  Select
                </button>
              </li>
            ))}
          </ul>
        ))}
    </fieldset>
  );
}
