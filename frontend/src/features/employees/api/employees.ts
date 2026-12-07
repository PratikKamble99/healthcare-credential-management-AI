import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { unwrap, useApi } from "../../../api/client";
import type { components } from "../../../api/schema";

export type Employee = components["schemas"]["Employee"];
export type EmployeeStatus = Employee["status"];
export type CreateEmployee = components["schemas"]["CreateRequest"];

export interface EmployeeFilters {
  q: string;
  status: EmployeeStatus | "";
  job_role: string;
  department: string;
}

export const employeeKeys = {
  all: ["employees"] as const,
  list: (filters: EmployeeFilters) =>
    [...employeeKeys.all, "list", filters] as const,
  detail: (id: string) => [...employeeKeys.all, "detail", id] as const,
};

export function useEmployees(filters: EmployeeFilters) {
  const api = useApi();
  return useInfiniteQuery({
    queryKey: employeeKeys.list(filters),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/v1/employees", {
          params: {
            query: {
              q: filters.q || null,
              status: filters.status || null,
              job_role: filters.job_role || null,
              department: filters.department || null,
              cursor: pageParam,
            },
          },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor,
  });
}

export function useEmployee(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: employeeKeys.detail(id),
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/employees/{employee_id}", {
          params: { path: { employee_id: id } },
        }),
      ),
  });
}

/** Each submission sends a fresh Idempotency-Key; the button is disabled while it runs. */
export function useCreateEmployee() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: CreateEmployee) =>
      unwrap(
        await api.POST("/v1/employees", {
          params: { header: { "Idempotency-Key": crypto.randomUUID() } },
          body,
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: employeeKeys.all }),
  });
}
