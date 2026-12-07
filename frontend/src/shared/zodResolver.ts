import {
  type FieldErrors,
  type FieldValues,
  type Resolver,
  set,
} from "react-hook-form";
import type { z } from "zod";

/** React Hook Form resolver for a Zod schema (a few lines instead of `@hookform/resolvers`).
 * Errors are nested by the issue path, so `items.0.name` lands where RHF looks for it. */
export function zodResolver<T extends FieldValues>(
  schema: z.ZodType<T>,
): Resolver<T> {
  return (values) => {
    const result = schema.safeParse(values);
    if (result.success) return { values: result.data, errors: {} };
    const errors: Record<string, unknown> = {};
    for (const issue of [...result.error.issues].reverse()) {
      // Reversed, so the first issue for a field is the one that stays.
      set(errors, issue.path.join("."), {
        type: issue.code,
        message: issue.message,
      });
    }
    return { values: {}, errors: errors as FieldErrors<T> };
  };
}
