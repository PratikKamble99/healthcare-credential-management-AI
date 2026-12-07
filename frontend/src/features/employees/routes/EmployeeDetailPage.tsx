import { Link, useParams } from "react-router";

import { ApiError } from "../../../api/client";
import { ErrorState } from "../../../shared/ErrorState";
import { LoadingState } from "../../../shared/LoadingState";
import { NotFound } from "../../../shared/Message";
import {
  CredentialTable,
  credentialTypeLabel,
} from "../../credentials/CredentialTable";
import { useEmployee } from "../api/employees";
import { EMPLOYEE_STATUS_LABELS } from "../labels";

export function EmployeeDetailPage() {
  const { employeeId = "" } = useParams();
  const detail = useEmployee(employeeId);
  if (detail.isPending) return <LoadingState label="Loading employee" />;
  if (detail.isError) {
    const status =
      detail.error instanceof ApiError ? detail.error.status : undefined;
    // 404 (no such employee, or another org's) and 422 (malformed ID) look the same.
    if (status === 404 || status === 422) return <NotFound />;
    return <ErrorState onRetry={() => void detail.refetch()} />;
  }
  const { employee, credentials, missing_credentials } = detail.data;
  const rows: [string, string][] = [
    ["Email", employee.email],
    ["Phone", employee.phone ?? "—"],
    ["Job role", employee.job_role],
    ["Department", employee.department ?? "—"],
    ["Hire date", employee.hire_date ?? "—"],
    ["NPI", employee.npi ?? "—"],
    ["Status", EMPLOYEE_STATUS_LABELS[employee.status]],
  ];

  return (
    <div className="space-y-8 p-6">
      <Link to=".." className="text-sm underline">
        Back to employees
      </Link>
      <section>
        <h1 className="text-xl font-semibold">
          {employee.first_name} {employee.last_name}
        </h1>
        <dl className="mt-2 grid max-w-md grid-cols-2 gap-1 text-sm">
          {rows.map(([term, value]) => (
            <div key={term} className="contents">
              <dt className="text-slate-600">{term}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <section aria-labelledby="missing-heading">
        <h2 id="missing-heading" className="text-lg font-semibold">
          Missing credentials
        </h2>
        {missing_credentials.length === 0 ? (
          <p className="text-sm text-slate-600">
            Nothing missing for this job role.
          </p>
        ) : (
          <ul className="mt-2 list-disc pl-6 text-sm">
            {missing_credentials.map((type) => (
              <li key={type}>{credentialTypeLabel(type)}</li>
            ))}
          </ul>
        )}
      </section>
      <section aria-labelledby="credentials-heading" className="space-y-2">
        <h2 id="credentials-heading" className="text-lg font-semibold">
          Credentials
        </h2>
        <CredentialTable items={credentials} />
      </section>
    </div>
  );
}
