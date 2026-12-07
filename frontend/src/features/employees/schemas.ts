import { z } from "zod";

// Mirrors the API's checks (backend/app/employees/schemas.py); the API stays the authority.
// Optional fields are "" when left blank and sent as null.
const NAME = z
  .string()
  .trim()
  .min(1, "Required.")
  .max(100, "Use at most 100 characters.");
const OPTIONAL_LABEL = z
  .string()
  .trim()
  .max(100, "Use at most 100 characters.");

export const onboardSchema = z.object({
  first_name: NAME,
  last_name: NAME,
  email: z
    .string()
    .trim()
    .max(254, "Use at most 254 characters.")
    .regex(/^[^@\s]+@[^@\s]+\.[^@\s]+$/, "Enter a valid email address."),
  phone: z
    .string()
    .trim()
    .regex(/^(\+?[0-9 ()\-.]{3,30})?$/, "Enter a valid phone number."),
  job_role: NAME,
  department: OPTIONAL_LABEL,
  hire_date: z.string(),
  npi: z
    .string()
    .trim()
    .regex(/^(\d{10})?$/, "An NPI is 10 digits."),
});
export type OnboardForm = z.infer<typeof onboardSchema>;
