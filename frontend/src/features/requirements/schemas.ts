import { z } from "zod";

// Mirrors the API (backend/app/employees/schemas.py RequirementsUpdate).
export const requirementsSchema = z.object({
  items: z
    .array(
      z.object({
        credential_type: z
          .string()
          .trim()
          .regex(
            /^[a-z0-9_]{1,64}$/,
            "Use lowercase letters, digits and _ (for example rn_license).",
          ),
        registry_check: z.boolean(),
      }),
    )
    .max(50, "A job role can require at most 50 credentials.")
    .superRefine((items, ctx) => {
      const seen = new Set<string>();
      items.forEach((item, index) => {
        if (seen.has(item.credential_type)) {
          ctx.addIssue({
            code: "custom",
            message: "This credential is already in the list.",
            path: [index, "credential_type"],
          });
        }
        seen.add(item.credential_type);
      });
    }),
});
export type RequirementsForm = z.infer<typeof requirementsSchema>;
