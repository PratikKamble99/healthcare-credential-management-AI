import { useQuery } from "@tanstack/react-query";

import { unwrap, useApi } from "../../api/client";
import type { components } from "../../api/schema";

export type Me = components["schemas"]["Me"];
export type Role = Me["role"];

export const ROLE_LABELS: Record<Role, string> = {
  hr: "HR",
  nurse: "Nurse",
  compliance_officer: "Compliance Officer",
  admin: "Admin",
};

/** The signed-in user. Role and status are re-read by the API on every request; this only
 * shapes the screens, the API still decides every permission. */
export function useMe() {
  const api = useApi();
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => unwrap(await api.GET("/v1/me")),
  });
}
