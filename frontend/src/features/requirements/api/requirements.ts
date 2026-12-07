import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, unwrap, useApi } from "../../../api/client";
import type { components } from "../../../api/schema";

export type Requirement = components["schemas"]["Requirement"];

export const requirementKeys = {
  all: ["requirements"] as const,
  jobRoles: ["requirements", "job-roles"] as const,
  forJobRole: (jobRole: string) => ["requirements", "list", jobRole] as const,
};

export function useJobRoles() {
  const api = useApi();
  return useQuery({
    queryKey: requirementKeys.jobRoles,
    queryFn: async () => unwrap(await api.GET("/v1/job-roles")),
  });
}

/** The job role's required credentials; the API's 404 ("requires nothing") is an empty list. */
export function useRequirements(jobRole: string) {
  const api = useApi();
  return useQuery({
    queryKey: requirementKeys.forJobRole(jobRole),
    queryFn: async (): Promise<Requirement[]> => {
      try {
        const result = await api.GET(
          "/v1/job-roles/{job_role}/required-credentials",
          { params: { path: { job_role: jobRole } } },
        );
        return unwrap(result).items;
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return [];
        throw error;
      }
    },
  });
}

/** Replace the job role's whole list (Compliance Officer). */
export function useReplaceRequirements(jobRole: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (items: Requirement[]) =>
      unwrap(
        await api.PUT("/v1/job-roles/{job_role}/required-credentials", {
          params: { path: { job_role: jobRole } },
          body: { items },
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: requirementKeys.all }),
  });
}
