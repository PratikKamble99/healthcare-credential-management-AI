import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { ErrorState } from "../../../shared/ErrorState";
import { LoadingState } from "../../../shared/LoadingState";
import { useJobRoles } from "../api/requirements";

function OtherJobRole() {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  return (
    <form
      className="flex items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        const jobRole = name.trim();
        if (jobRole) void navigate(encodeURIComponent(jobRole));
      }}
    >
      <label className="text-sm">
        Another job role
        <input
          value={name}
          maxLength={100}
          onChange={(e) => {
            setName(e.target.value);
          }}
          className="mt-1 block rounded border border-slate-300 px-2 py-1"
        />
      </label>
      <button
        type="submit"
        className="rounded border border-slate-400 px-3 py-1"
      >
        Open
      </button>
    </form>
  );
}

/** Job roles in the org and how many credentials each requires. */
export function JobRolesPage() {
  const jobRoles = useJobRoles();
  return (
    <section className="space-y-4 p-6">
      <h1 className="text-xl font-semibold">Required credentials</h1>
      {jobRoles.isPending ? (
        <LoadingState label="Loading job roles" />
      ) : jobRoles.isError ? (
        <ErrorState onRetry={() => void jobRoles.refetch()} />
      ) : jobRoles.data.items.length === 0 ? (
        <p className="text-slate-600">No job roles yet.</p>
      ) : (
        <table className="w-full max-w-xl text-left text-sm">
          <thead>
            <tr className="border-b">
              <th className="py-2">Job role</th>
              <th>Required credentials</th>
            </tr>
          </thead>
          <tbody>
            {jobRoles.data.items.map((item) => (
              <tr key={item.job_role} className="border-b">
                <td className="py-2">
                  <Link
                    to={encodeURIComponent(item.job_role)}
                    className="underline"
                  >
                    {item.job_role}
                  </Link>
                </td>
                <td>{item.requirement_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <OtherJobRole />
    </section>
  );
}
