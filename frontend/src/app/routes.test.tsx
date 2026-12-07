import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { me, problem, renderAt } from "../test/render";
import { server } from "../test/setup";

describe("app shell", () => {
  it("sends the user to their role's workspace with the bearer token", async () => {
    let authorization: string | null = null;
    server.use(
      http.get("*/v1/me", ({ request }) => {
        authorization = request.headers.get("Authorization");
        return HttpResponse.json(me("nurse"));
      }),
      http.get("*/v1/me/credentials", () => HttpResponse.json({ items: [] })),
    );
    renderAt("/");
    expect(
      await screen.findByRole("heading", { name: "My credentials" }),
    ).toBeDefined();
    expect(authorization).toBe("Bearer test-token");
  });

  it("shows no access for another role's area", async () => {
    renderAt("/hr", "compliance_officer");
    expect(
      await screen.findByRole("heading", { name: "No access" }),
    ).toBeDefined();
  });

  it("shows the account page for a deactivated user", async () => {
    server.use(http.get("*/v1/me", () => problem(403, "user_deactivated")));
    renderAt("/");
    expect(
      await screen.findByRole("heading", { name: "Account deactivated" }),
    ).toBeDefined();
  });

  it("signs in again on 401", async () => {
    server.use(http.get("*/v1/me", () => problem(401, "not_authenticated")));
    const auth = renderAt("/");
    await vi.waitFor(() => {
      expect(auth.signIn).toHaveBeenCalledOnce();
    });
  });

  it("shows an error with retry on a server error", async () => {
    server.use(http.get("*/v1/me", () => problem(500, "internal_error")));
    renderAt("/");
    expect(await screen.findByRole("alert")).toBeDefined();
    expect(screen.getByRole("button", { name: "Try again" })).toBeDefined();
  });

  it("shows not found for an unknown account state", async () => {
    renderAt("/account/whatever", "hr");
    expect(
      await screen.findByRole("heading", { name: "Page not found" }),
    ).toBeDefined();
  });
});
