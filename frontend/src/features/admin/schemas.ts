import { z } from "zod";

// Mirrors the API's checks (backend/app/users/schemas.py); the API stays the authority.
const ROLE = z.enum(["hr", "nurse", "compliance_officer", "admin"]);
const DISPLAY_NAME = z
  .string()
  .trim()
  .min(1, "Enter a name.")
  .max(200, "Use at most 200 characters.");
const EMPLOYEE = z.string().nullable();

function nurseNeedsEmployee(value: {
  role: string;
  employee_id: string | null;
}) {
  return value.role !== "nurse" || value.employee_id !== null;
}
const NURSE_RULE = {
  message: "Choose the employee this nurse account belongs to.",
  path: ["employee_id"],
};

export const inviteSchema = z
  .object({
    email: z
      .string()
      .trim()
      .max(254, "Use at most 254 characters.")
      .regex(/^[^@\s]+@[^@\s]+\.[^@\s]+$/, "Enter a valid email address."),
    display_name: DISPLAY_NAME,
    role: ROLE,
    employee_id: EMPLOYEE,
  })
  .refine(nurseNeedsEmployee, NURSE_RULE);
export type InviteForm = z.infer<typeof inviteSchema>;

export const editSchema = z
  .object({ display_name: DISPLAY_NAME, role: ROLE, employee_id: EMPLOYEE })
  .refine(nurseNeedsEmployee, NURSE_RULE);
export type EditForm = z.infer<typeof editSchema>;

export const deactivateSchema = z.object({
  reason: z
    .string()
    .trim()
    .min(1, "Give a reason.")
    .max(500, "Use at most 500 characters."),
});
export type DeactivateForm = z.infer<typeof deactivateSchema>;
