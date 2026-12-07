import { cleanup, configure } from "@testing-library/react";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll } from "vitest";

/** Shared mock API; each test adds its handlers with `server.use(...)`. */
export const server = setupServer();

// The first render in each file is slow while modules warm up; the 1 s default made
// `findBy*` time out on a busy machine.
configure({ asyncUtilTimeout: 5000 });

beforeAll(() => {
  server.listen({ onUnhandledFrame: "error" });
});
afterEach(() => {
  cleanup();
  server.resetHandlers();
});
afterAll(() => {
  server.close();
});
