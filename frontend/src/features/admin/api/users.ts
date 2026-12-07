import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { unwrap, useApi } from "../../../api/client";
import type { components } from "../../../api/schema";
import type { Role } from "../../account/useMe";

export type User = components["schemas"]["User"];
export type UserStatus = User["status"];
export type DirectoryEntry = components["schemas"]["DirectoryEntry"];
export type InviteRequest = components["schemas"]["InviteRequest"];
export type UpdateRequest =
  components["schemas"]["app__users__schemas__UpdateRequest"];

export interface UserFilters {
  q: string;
  role: Role | "";
  status: UserStatus | "";
}

export const adminKeys = {
  users: ["admin", "users"] as const,
  userList: (filters: UserFilters) => [...adminKeys.users, filters] as const,
  user: (id: string) => ["admin", "user", id] as const,
  directory: (q: string) => ["admin", "directory", q] as const,
};

export function useUsers(filters: UserFilters) {
  const api = useApi();
  return useInfiniteQuery({
    queryKey: adminKeys.userList(filters),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/v1/admin/users", {
          params: {
            query: {
              q: filters.q || null,
              role: filters.role || null,
              status: filters.status || null,
              cursor: pageParam,
            },
          },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor,
  });
}

export function useUser(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: adminKeys.user(id),
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/admin/users/{user_id}", {
          params: { path: { user_id: id } },
        }),
      ),
  });
}

/** Unlinked employees whose name matches `q`. Every lookup is audited by the API, so the
 * caller runs it on an explicit search, not on each keystroke. */
export function useDirectory(q: string) {
  const api = useApi();
  return useQuery({
    queryKey: adminKeys.directory(q),
    enabled: q !== "",
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/admin/employee-directory", {
          params: { query: { q, unlinked_only: true } },
        }),
      ),
  });
}

/** Refresh the list and this user's page after any change. */
function useRefresh(id?: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: adminKeys.users }),
      id && queryClient.invalidateQueries({ queryKey: adminKeys.user(id) }),
    ]);
}

// Each submission gets a fresh Idempotency-Key; buttons are disabled while one is in
// flight, so a double click cannot send it twice.
const newKey = () => crypto.randomUUID();

export function useInviteUser() {
  const api = useApi();
  const refresh = useRefresh();
  return useMutation({
    mutationFn: async (body: InviteRequest) =>
      unwrap(
        await api.POST("/v1/admin/users", {
          params: { header: { "Idempotency-Key": newKey() } },
          body,
        }),
      ),
    onSuccess: refresh,
  });
}

export function useUpdateUser(id: string) {
  const api = useApi();
  const refresh = useRefresh(id);
  return useMutation({
    mutationFn: async (body: UpdateRequest) =>
      unwrap(
        await api.PATCH("/v1/admin/users/{user_id}", {
          params: { path: { user_id: id } },
          body,
        }),
      ),
    onSuccess: refresh,
  });
}

export function useDeactivateUser(id: string) {
  const api = useApi();
  const refresh = useRefresh(id);
  return useMutation({
    mutationFn: async (reason: string) =>
      unwrap(
        await api.POST("/v1/admin/users/{user_id}/deactivate", {
          params: {
            path: { user_id: id },
            header: { "Idempotency-Key": newKey() },
          },
          body: { reason },
        }),
      ),
    onSuccess: refresh,
  });
}

export function useReactivateUser(id: string) {
  const api = useApi();
  const refresh = useRefresh(id);
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/v1/admin/users/{user_id}/reactivate", {
          params: {
            path: { user_id: id },
            header: { "Idempotency-Key": newKey() },
          },
        }),
      ),
    onSuccess: refresh,
  });
}

export function useResendInvite(id: string) {
  const api = useApi();
  const refresh = useRefresh(id);
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/v1/admin/users/{user_id}/resend-invite", {
          params: { path: { user_id: id } },
        }),
      ),
    onSuccess: refresh,
  });
}
