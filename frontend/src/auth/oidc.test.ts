import { describe, expect, it } from "vitest";

import { safeReturnPath } from "./oidc";

describe("safeReturnPath", () => {
  it.each([
    ["/hr/employees?q=1#top", "/hr/employees?q=1#top"],
    ["/", "/"],
    ["//evil.example/x", "/"],
    ["https://evil.example/", "/"],
    ["/auth/callback?code=x", "/"],
    [undefined, "/"],
    [42, "/"],
  ])("%s -> %s", (value, expected) => {
    expect(safeReturnPath(value)).toBe(expected);
  });
});
