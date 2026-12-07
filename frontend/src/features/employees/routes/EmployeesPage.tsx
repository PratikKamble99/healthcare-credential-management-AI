import { useState } from "react";
import { Link } from "react-router";

import { ErrorState } from "../../../shared/ErrorState";
import { LoadingState } from "../../../shared/LoadingState";
import {
  type EmployeeFilters,
  type EmployeeStatus,
  useEmployees,
} from "../api/employees";
import { EMPLOYEE_STATUS_LABELS } from "../labels";

const NO_FILTERS: EmployeeFilters = {
  q: "",
  status: "",
  job_role: "",
  department: "",
};
const INPUT = "mt-1 block rounded border border-slate-300 px-2 py-1";

function Filters({ onApply }: { onApply: (filters: EmployeeFilters) => void }) {
  const [draft, setDraft] = useState(NO_FILTERS);
  const text = (name: "q" | "job_role" | "department", label: string) => (
    <label className="text-sm">
      {label}
      <input
        value={draft[name]}
        onChange={(e) => {
          setDraft({ ...draft, [name]: e.target.value });
        }}
        className={INPUT}
      />
    </label>
  );
  return (
    <form
      role="search"
      className="flex flex-wrap items-end gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        onApply({
          q: draft.q.trim(),
          status: draft.status,
          job_role: draft.job_role.trim(),
          department: draft.department.trim(),
        });
      }}
    >
      {text("q", "Name")}
      {text("job_role", "Job role")}
      {text("department", "Department")}
      <label className="text-sm">
        Status
        <select
          value={draft.status}
          onChange={(e) => {
            setDraft({
              ...draft,
              status: e.target.value as EmployeeStatus | "",
            });
          }}
          className={INPUT}
        >
          <option value="">All statuses</option>
          {Object.entries(EMPLOYEE_STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <button
        type="submit"
        className="rounded border border-slate-400 px-3 py-1"
      >
        Apply
      </button>
    </form>
  );
}

function EmployeeTable({ filters }: { filters: EmployeeFilters }) {
  const employees = useEmployees(filters);
  if (employees.isPending) return <LoadingState label="Loading employees" />;
  if (employees.isError) {
    return <ErrorState onRetry={() => void employees.refetch()} />;
  }
  const items = employees.data.pages.flatMap((page) => page.items);
  if (items.length === 0) {
    return <p className="py-6 text-slate-600">No employees match.</p>;
  }
  return (
    <>
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b">
            <th className="py-2">Name</th>
            <th>Job role</th>
            <th>Department</th>
            <th>Status</th>
            <th>Compliance</th>
          </tr>
        </thead>
        <tbody>
          {items.map((employee) => (
            <tr key={employee.id} className="border-b">
              <td className="py-2">
                <Link to={`employees/${employee.id}`} className="underline">
                  {employee.name}
                </Link>
              </td>
              <td>{employee.job_role}</td>
              <td>{employee.department ?? "—"}</td>
              <td>{EMPLOYEE_STATUS_LABELS[employee.status]}</td>
              <td>{employee.compliance_status ?? "Not checked yet"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {employees.hasNextPage && (
        <button
          type="button"
          disabled={employees.isFetchingNextPage}
          onClick={() => void employees.fetchNextPage()}
          className="mt-4 rounded border border-slate-400 px-3 py-1"
        >
          {employees.isFetchingNextPage ? "Loading…" : "Load more"}
        </button>
      )}
    </>
  );
}

export function EmployeesPage({ canOnboard }: { canOnboard: boolean }) {
  const [filters, setFilters] = useState(NO_FILTERS);
  return (
    <section className="space-y-4 p-6">
      <div className="flex items-center">
        <h1 className="text-xl font-semibold">Employees</h1>
        {canOnboard && (
          <Link
            to="employees/new"
            className="ml-auto rounded bg-slate-800 px-3 py-1.5 text-white"
          >
            Onboard employee
          </Link>
        )}
      </div>
      <Filters onApply={setFilters} />
      <EmployeeTable filters={filters} />
    </section>
  );
}
