import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { Link, useNavigate } from "react-router";

import { errorMessage } from "../../../shared/errorMessage";
import { Field, INPUT_CLASS } from "../../../shared/Field";
import { zodResolver } from "../../../shared/zodResolver";
import { ROLE_LABELS } from "../../account/useMe";
import { type DirectoryEntry, useInviteUser } from "../api/users";
import { EmployeePicker } from "../components/EmployeePicker";
import { ADMIN_ERRORS } from "../labels";
import { type InviteForm, inviteSchema } from "../schemas";

export function InviteUserPage() {
  const navigate = useNavigate();
  const invite = useInviteUser();
  const [employee, setEmployee] = useState<DirectoryEntry | null>(null);
  const form = useForm<InviteForm>({
    resolver: zodResolver(inviteSchema),
    defaultValues: {
      email: "",
      display_name: "",
      role: "hr",
      employee_id: null,
    },
  });
  const { errors } = form.formState;
  const isNurse = useWatch({ control: form.control, name: "role" }) === "nurse";

  const onSubmit = form.handleSubmit((values) => {
    invite.mutate(
      { ...values, employee_id: isNurse ? values.employee_id : null },
      {
        onSuccess: (created) => {
          void navigate(`/admin/users/${created.id}`);
        },
      },
    );
  });

  return (
    <section className="space-y-4 p-6">
      <Link to="/admin" className="text-sm underline">
        Back to users
      </Link>
      <h1 className="text-xl font-semibold">Add user</h1>
      <p className="text-sm text-slate-600">
        The person gets an invitation and signs in with the identity provider.
      </p>
      <form onSubmit={(e) => void onSubmit(e)} className="space-y-4" noValidate>
        <Field label="Email" error={errors.email?.message}>
          <input
            type="email"
            {...form.register("email")}
            className={INPUT_CLASS}
          />
        </Field>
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
          <div>
            <EmployeePicker
              selected={employee}
              onSelect={(entry) => {
                setEmployee(entry);
                form.setValue("employee_id", entry.employee_id, {
                  shouldValidate: true,
                });
              }}
            />
            {errors.employee_id && (
              <p className="mt-1 text-sm text-red-700">
                {errors.employee_id.message}
              </p>
            )}
          </div>
        )}
        {invite.isError && (
          <p role="alert" className="text-red-700">
            {errorMessage(invite.error, ADMIN_ERRORS)}
          </p>
        )}
        <button
          type="submit"
          disabled={invite.isPending}
          className="rounded bg-slate-800 px-3 py-1.5 text-white disabled:opacity-50"
        >
          {invite.isPending ? "Sending invitation…" : "Send invitation"}
        </button>
      </form>
    </section>
  );
}
