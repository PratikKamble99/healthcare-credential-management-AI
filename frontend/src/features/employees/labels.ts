import type { EmployeeStatus } from "./api/employees";

export const EMPLOYEE_STATUS_LABELS: Record<EmployeeStatus, string> = {
  onboarding: "Onboarding",
  active: "Active",
  inactive: "Inactive",
};

export const EMPLOYEE_ERRORS: Record<string, string> = {
  duplicate: "An employee with this email already exists.",
};
