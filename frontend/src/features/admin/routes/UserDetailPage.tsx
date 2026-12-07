import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { Link, useParams } from "react-router";

import { ApiError } from "../../../api/client";
import { errorMessage } from "../../../shared/errorMessage";
import { ErrorState } from "../../../shared/ErrorState";
import { Field, INPUT_CLASS } from "../../../shared/Field";
import { LoadingState } from "../../../shared/LoadingState";
import { NotFound } from "../../../shared/Message";
import { zodResolver } from "../../../shared/zodResolver";
import { ROLE_LABELS, useMe } from "../../account/useMe";
import {
  type DirectoryEntry,
  type UpdateRequest,
  type User,
  useDeactivateUser,
  useReactivateUser,
  useResendInvite,
  useUpdateUser,
  useUser,
} from "../api/users";
import { EmployeePicker } from "../components/EmployeePicker";
import {
  ADMIN_ERRORS,
  formatDateTime,
  HISTORY_LABELS,
  historyValue,
  STATUS_LABELS,
} from "../labels";
import {
  type DeactivateForm,
  deactivateSchema,
  type EditForm,
  editSchema,
} from "../schemas";

const BUTTON = "rounded border border-slate-400 px-3 py-1 disabled:opacity-50";
const PRIMARY =
  "rounded bg-slate-800 px-3 py-1.5 text-white disabled:opacity-50";

function Failure({ error }: { error: unknown }) {
  return (
    <p role="alert" className="text-red-700">
      {errorMessage(error, ADMIN_ERRORS)}
    </p>
  );
}

/** Name, role and the nurse's employee link. Sends only what changed, with the version
 * it was read at, so a concurrent change is refused instead of overwritten. */
function EditUser({ user }: { user: User }) {
  const update = useUpdateUser(user.id);
  const [picked, setPicked] = useState<DirectoryEntry | null>(null);
  const [changingEmployee, setChangingEmployee] = useState(false);
  const form = useForm<EditForm>({
    resolver: zodResolver(editSchema),
    defaultValues: {
      display_name: user.display_name,
      role: user.role,
      employee_id: user.employee_id,
    },
  });
  const { errors, isDirty } = form.formState;
  const isNurse = useWatch({ control: form.control, name: "role" }) === "nurse";

  const onSubmit = form.handleSubmit((values) => {
    const body: UpdateRequest = { version: user.version };
    if (values.display_name !== user.display_name)
      body.display_name = values.display_name;
    if (values.role !== user.role) body.role = values.role;
    if (isNurse && values.employee_id !== user.employee_id)
      body.employee_id = values.employee_id;
    update.mutate(body);
  });

  return (
    <form
      onSubmit={(e) => void onSubmit(e)}
      className="space-y-4"
      noValidate
      aria-labelledby="edit-heading"
    >
      <h2 id="edit-heading" className="text-lg font-semibold">
        Details and role
      </h2>
      <Field label="Name" error={errors.display_name?.message}>
        <input {...form.register("display_name")} className={INPUT_CLASS} />
      </Field>
      <Field label="Role" error={errors.role?.message}>
        <select {...form.register("role")} className={INPUT_CLASS}>
          {Object.entries(ROLE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      {isNurse && (
        <div className="space-y-2">
          {form.getValues("employee_id") && !changingEmployee && !picked ? (
            <p className="text-sm">
              Linked to an employee.{" "}
              <button
                type="button"
                onClick={() => {
                  setChangingEmployee(true);
                }}
                className="underline"
              >
                Change employee
              </button>
            </p>
          ) : (
            <EmployeePicker
              selected={picked}
              onSelect={(entry) => {
                setPicked(entry);
                form.setValue("employee_id", entry.employee_id, {
                  shouldDirty: true,
                  shouldValidate: true,
                });
              }}
            />
          )}
          {errors.employee_id && (
            <p className="text-sm text-red-700">{errors.employee_id.message}</p>
          )}
        </div>
      )}
      {update.isError && <Failure error={update.error} />}
      <button
        type="submit"
        disabled={!isDirty || update.isPending}
        className={PRIMARY}
      >
        {update.isPending ? "Saving…" : "Save changes"}
      </button>
    </form>
  );
}

function Deactivate({ user }: { user: User }) {
  const deactivate = useDeactivateUser(user.id);
  const form = useForm<DeactivateForm>({
    resolver: zodResolver(deactivateSchema),
    defaultValues: { reason: "" },
  });
  const onSubmit = form.handleSubmit(({ reason }) => {
    deactivate.mutate(reason);
  });
  return (
    <form onSubmit={(e) => void onSubmit(e)} className="space-y-2" noValidate>
      <Field
        label="Reason for deactivating"
        error={form.formState.errors.reason?.message}
      >
        <input {...form.register("reason")} className={INPUT_CLASS} />
      </Field>
      {deactivate.isError && <Failure error={deactivate.error} />}
      <button type="submit" disabled={deactivate.isPending} className={BUTTON}>
        {deactivate.isPending ? "Deactivating…" : "Deactivate user"}
      </button>
    </form>
  );
}

function AccountActions({ user }: { user: User }) {
  const reactivate = useReactivateUser(user.id);
  const resend = useResendInvite(user.id);
  return (
    <section aria-labelledby="account-heading" className="space-y-3">
      <h2 id="account-heading" className="text-lg font-semibold">
        Account
      </h2>
      {user.status === "deactivated" ? (
        <>
          <button
            type="button"
            disabled={reactivate.isPending}
            onClick={() => {
              reactivate.mutate();
            }}
            className={BUTTON}
          >
            Reactivate user
          </button>
          {reactivate.isError && <Failure error={reactivate.error} />}
        </>
      ) : (
        <>
          {(user.status === "invited" || user.status === "expired") && (
            <div className="space-y-2">
              <button
                type="button"
                disabled={resend.isPending}
                onClick={() => {
                  resend.mutate();
                }}
                className={BUTTON}
              >
                Resend invitation
              </button>
              {resend.isSuccess && (
                <p role="status" className="text-sm">
                  Invitation sent. It expires{" "}
                  {formatDateTime(resend.data.invite_expires_at)}.
                </p>
              )}
              {resend.isError && <Failure error={resend.error} />}
            </div>
          )}
          <Deactivate user={user} />
        </>
      )}
    </section>
  );
}

export function UserDetailPage() {
  const { userId = "" } = useParams();
  const detail = useUser(userId);
  const me = useMe();
  if (detail.isPending) return <LoadingState label="Loading user" />;
  if (detail.isError) {
    const status =
      detail.error instanceof ApiError ? detail.error.status : undefined;
    // An invalid ID is refused as 422; both mean "no such user" to the Admin.
    if (status === 404 || status === 422) return <NotFound />;
    return <ErrorState onRetry={() => void detail.refetch()} />;
  }
  const { user, history } = detail.data;
  const actorName = (id: string | null) =>
    id === null ? "System" : id === me.data?.user_id ? "You" : "An Admin";

  return (
    <div className="space-y-8 p-6">
      <Link to="/admin" className="text-sm underline">
        Back to users
      </Link>
      <section>
        <h1 className="text-xl font-semibold">{user.display_name}</h1>
        <dl className="mt-2 grid max-w-md grid-cols-2 gap-1 text-sm">
          <dt className="text-slate-600">Email</dt>
          <dd>{user.email}</dd>
          <dt className="text-slate-600">Role</dt>
          <dd>{ROLE_LABELS[user.role]}</dd>
          <dt className="text-slate-600">Status</dt>
          <dd>{STATUS_LABELS[user.status]}</dd>
          <dt className="text-slate-600">Last sign-in</dt>
          <dd>{formatDateTime(user.last_login_at)}</dd>
        </dl>
      </section>
      {/* Remount after each saved change so the form starts from the new values. */}
      <EditUser key={user.version} user={user} />
      <AccountActions
        key={`${user.status}-${String(user.version)}`}
        user={user}
      />
      <section aria-labelledby="history-heading">
        <h2 id="history-heading" className="text-lg font-semibold">
          History
        </h2>
        {history.length === 0 ? (
          <p className="text-sm text-slate-600">No changes recorded.</p>
        ) : (
          <table className="mt-2 w-full text-left text-sm">
            <thead>
              <tr className="border-b">
                <th className="py-2">When</th>
                <th>What</th>
                <th>From</th>
                <th>To</th>
                <th>By</th>
              </tr>
            </thead>
            <tbody>
              {history.map((item, index) => (
                <tr key={`${item.at}-${String(index)}`} className="border-b">
                  <td className="py-2">{formatDateTime(item.at)}</td>
                  <td>{HISTORY_LABELS[item.action] ?? item.action}</td>
                  <td>{historyValue(item.old_value)}</td>
                  <td>{historyValue(item.new_value)}</td>
                  <td>{actorName(item.actor_id)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
