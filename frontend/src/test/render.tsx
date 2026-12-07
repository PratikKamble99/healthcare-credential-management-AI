import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";

import { ApiContext, createApiClient } from "../api/client";
import { AppRoutes } from "../app/routes";
import { type Auth, AuthContext } from "../auth/context";
import type { Me, Role } from "../features/account/useMe";
import { server } from "./setup";

export const PROBLEM = { "Content-Type": "application/problem+json" };

export function problem(status: number, code: string) {
  return HttpResponse.json({ code }, { status, headers: PROBLEM });
}

export function me(role: Role): Me {
  return {
    user_id: "00000000-0000-4000-8000-000000000001",
    org_id: "00000000-0000-4000-8000-000000000002",
    role,
    status: "active",
    employee_id: null,
    display_name: "Test User",
    feature_flags: [],
  };
}

/** Render the whole app at `path`, signed in, against the MSW mock API. */
export function renderAt(path: string, role?: Role) {
  if (role) server.use(http.get("*/v1/me", () => HttpResponse.json(me(role))));
  const auth: Auth = {
    accessToken: () => Promise.resolve("test-token"),
    signIn: vi.fn(() => Promise.resolve()),
    signOut: vi.fn(() => Promise.resolve()),
  };
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <AuthContext value={auth}>
      <ApiContext value={createApiClient(auth.accessToken)}>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={[path]}>
            <AppRoutes />
          </MemoryRouter>
        </QueryClientProvider>
      </ApiContext>
    </AuthContext>,
  );
  return auth;
}
