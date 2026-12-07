import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router";

import { errorMessage } from "../../../shared/errorMessage";
import { Field, INPUT_CLASS } from "../../../shared/Field";
import { zodResolver } from "../../../shared/zodResolver";
import { useCreateEmployee } from "../api/employees";
import { EMPLOYEE_ERRORS } from "../labels";
import { type OnboardForm, onboardSchema } from "../schemas";

const FIELDS: {
  name: keyof OnboardForm;
  label: string;
  type?: string;
}[] = [
  { name: "first_name", label: "First name" },
  { name: "last_name", label: "Last name" },
  { name: "email", label: "Email", type: "email" },
  { name: "phone", label: "Phone (optional)", type: "tel" },
  { name: "job_role", label: "Job role" },
  { name: "department", label: "Department (optional)" },
  { name: "hire_date", label: "Hire date (optional)", type: "date" },
  { name: "npi", label: "NPI (optional)" },
];

const orNull = (value: string) => value || null;

export function OnboardEmployeePage() {
  const navigate = useNavigate();
  const create = useCreateEmployee();
  const form = useForm<OnboardForm>({
    resolver: zodResolver(onboardSchema),
    defaultValues: Object.fromEntries(FIELDS.map((f) => [f.name, ""])),
  });
  const { errors } = form.formState;

  const onSubmit = form.handleSubmit((values) => {
    create.mutate(
      {
        ...values,
        phone: orNull(values.phone),
        department: orNull(values.department),
        hire_date: orNull(values.hire_date),
        npi: orNull(values.npi),
      },
      {
        onSuccess: (created) => {
          // The new record shows what its job role still needs (PRD F2).
          void navigate(`../employees/${created.id}`);
        },
      },
    );
  });

  return (
    <section className="space-y-4 p-6">
      <Link to=".." className="text-sm underline">
        Back to employees
      </Link>
      <h1 className="text-xl font-semibold">Onboard employee</h1>
      <form onSubmit={(e) => void onSubmit(e)} className="space-y-4" noValidate>
        {FIELDS.map((field) => (
          <Field
            key={field.name}
            label={field.label}
            error={errors[field.name]?.message}
          >
            <input
              type={field.type ?? "text"}
              {...form.register(field.name)}
              className={INPUT_CLASS}
            />
          </Field>
        ))}
        {create.isError && (
          <p role="alert" className="text-red-700">
            {errorMessage(create.error, EMPLOYEE_ERRORS)}
          </p>
        )}
        <button
          type="submit"
          disabled={create.isPending}
          className="rounded bg-slate-800 px-3 py-1.5 text-white disabled:opacity-50"
        >
          {create.isPending ? "Saving…" : "Create employee"}
        </button>
      </form>
    </section>
  );
}
