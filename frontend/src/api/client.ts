import createClient from "openapi-fetch";
import { createContext, use } from "react";

import type { paths } from "./schema";

export type ApiClient = ReturnType<typeof createClient<paths>>;

/** An API failure: the HTTP status and the problem+json `code` (ERROR_HANDLING.md). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string | undefined,
  ) {
    super(`API error ${String(status)}${code ? ` (${code})` : ""}`);
    this.name = "ApiError";
  }
}

/** Same-origin client (dev: Vite proxies /v1) that sends the current access token. */
export function createApiClient(accessToken: () => Promise<string>): ApiClient {
  const client = createClient<paths>({ baseUrl: window.location.origin });
  client.use({
    async onRequest({ request }) {
      request.headers.set("Authorization", `Bearer ${await accessToken()}`);
      return request;
    },
  });
  return client;
}

/** Unwrap an openapi-fetch result, turning an error response into an ApiError. */
export function unwrap<T>({
  data,
  error,
  response,
}: {
  data?: T;
  error?: unknown;
  response: Response;
}): T {
  if (error !== undefined || data === undefined) {
    const code =
      typeof error === "object" && error !== null && "code" in error
        ? String(error.code)
        : undefined;
    throw new ApiError(response.status, code);
  }
  return data;
}

export const ApiContext = createContext<ApiClient | null>(null);

export function useApi(): ApiClient {
  const api = use(ApiContext);
  if (!api) throw new Error("useApi needs an ApiContext");
  return api;
}
