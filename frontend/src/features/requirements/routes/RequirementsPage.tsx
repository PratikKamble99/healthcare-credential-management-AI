import { useFieldArray, useForm } from "react-hook-form";
import { Link, useParams } from "react-router";

import { errorMessage } from "../../../shared/errorMessage";
import { ErrorState } from "../../../shared/ErrorState";
import { LoadingState } from "../../../shared/LoadingState";
import { zodResolver } from "../../../shared/zodResolver";
import {
  type Requirement,
  useReplaceRequirements,
  useRequirements,
} from "../api/requirements";
import { type RequirementsForm, requirementsSchema } from "../schemas";

/** RHF field path for row `index` (its path type needs the number itself). */
function fieldPath<F extends "credential_type" | "registry_check">(
  index: number,
  name: F,
) {
  // eslint-disable-next-line @typescript-eslint/restrict-template-expressions -- RHF paths embed array indices
  return `items.${index}.${name}` as const;
}

function RequirementsEditor({
  jobRole,
  saved,
}: {
  jobRole: string;
  saved: Requirement[];
}) {
  const replace = useReplaceRequirements(jobRole);
  const form = useForm<RequirementsForm>({
    resolver: zodResolver(requirementsSchema),
    defaultValues: { items: saved },
  });
  const { fields, append, remove } = useFieldArray({
    control: form.control,
    name: "items",
  });
  const { errors, isDirty } = form.formState;

  const onSubmit = form.handleSubmit(({ items }) => {
    replace.mutate(items, {
      onSuccess: (result) => {
        form.reset({ items: result.items });
      },
    });
  });

  return (
    <form onSubmit={(e) => void onSubmit(e)} className="space-y-4" noValidate>
      {fields.length === 0 ? (
        <p className="text-sm text-slate-600">
          This job role requires no credentials.
        </p>
      ) : (
        <ul className="space-y-2">
          {fields.map((field, index) => {
            const error = errors.items?.[index]?.credential_type?.message;
            return (
              <li key={field.id} className="flex flex-wrap items-start gap-3">
                <div>
                  <label className="text-sm">
                    Credential {index + 1}
                    <input
                      {...form.register(fieldPath(index, "credential_type"))}
                      className="mt-1 block rounded border border-slate-300 px-2 py-1"
                    />
                  </label>
                  {error && <p className="text-sm text-red-700">{error}</p>}
                </div>
                <label className="mt-6 flex items-center gap-1 text-sm">
                  <input
                    type="checkbox"
                    {...form.register(fieldPath(index, "registry_check"))}
                  />
                  Check government registry
                </label>
                <button
                  type="button"
                  onClick={() => {
                    remove(index);
                  }}
                  aria-label={`Remove credential ${String(index + 1)}`}
                  className="mt-6 text-sm underline"
                >
                  Remove
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {errors.items?.message && (
        <p className="text-sm text-red-700">{errors.items.message}</p>
      )}
      <div className="flex gap-3">
        <button
          type="button"
          onClick={() => {
            append({ credential_type: "", registry_check: false });
          }}
          className="rounded border border-slate-400 px-3 py-1"
        >
          Add credential
        </button>
        <button
          type="submit"
          disabled={!isDirty || replace.isPending}
          className="rounded bg-slate-800 px-3 py-1.5 text-white disabled:opacity-50"
        >
          {replace.isPending ? "Saving…" : "Save list"}
        </button>
      </div>
      {replace.isError && (
        <p role="alert" className="text-red-700">
          {errorMessage(replace.error)}
        </p>
      )}
      {replace.isSuccess && !isDirty && (
        <p role="status" className="text-sm">
          Saved.
        </p>
      )}
    </form>
  );
}

/** One job role's required credentials. Saving replaces the whole list (API_SPEC §3). */
export function RequirementsPage() {
  const { jobRole = "" } = useParams();
  const requirements = useRequirements(jobRole);
  return (
    <section className="space-y-4 p-6">
      <Link to=".." className="text-sm underline">
        Back to job roles
      </Link>
      <h1 className="text-xl font-semibold">{jobRole}</h1>
      <p className="text-sm text-slate-600">
        Employees in this job role must hold these credentials. A registry check
        verifies the credential with the government registry.
      </p>
      {requirements.isPending ? (
        <LoadingState label="Loading required credentials" />
      ) : requirements.isError ? (
        <ErrorState onRetry={() => void requirements.refetch()} />
      ) : (
        <RequirementsEditor
          key={jobRole}
          jobRole={jobRole}
          saved={requirements.data}
        />
      )}
    </section>
  );
}
