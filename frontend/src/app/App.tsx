import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { UserManager } from "oidc-client-ts";
import { useState } from "react";
import { BrowserRouter } from "react-router";

import { ApiContext, ApiError, createApiClient } from "../api/client";
import { AuthProvider } from "../auth/AuthProvider";
import { useAuth } from "../auth/context";
import { AppRoutes } from "./routes";

/** Retry server and network errors only; a 4xx will not change on retry. */
function retry(failures: number, error: unknown): boolean {
  return failures < 2 && !(error instanceof ApiError && error.status < 500);
}

function SignedInApp() {
  const auth = useAuth();
  const [api] = useState(() => createApiClient(auth.accessToken));
  const [queryClient] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry } } }),
  );
  return (
    <ApiContext value={api}>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </QueryClientProvider>
    </ApiContext>
  );
}

export function App({ manager }: { manager: UserManager }) {
  return (
    <AuthProvider manager={manager}>
      <SignedInApp />
    </AuthProvider>
  );
}
