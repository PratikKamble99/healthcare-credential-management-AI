import { fireEvent, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { problem, renderAt } from "../../../test/render";
import { server } from "../../../test/setup";
import type { DirectoryEntry, User } from "../api/users";

const USER_ID = "00000000-0000-4000-8000-0000000000aa";
const EMPLOYEE_ID = "00000000-0000-4000-8000-0000000000ee";

function user(overrides: Partial<User> = {}): User {
  return {
    id: USER_ID,
    email: "pat.example@example.test",
    display_name: "Pat Example",
    role: "hr",
    status: "active",
    employee_id: null,
    last_login_at: null,
    version: 3,
    ...overrides,
  };
}

const ENTRY: DirectoryEntry = {
  employee_id: EMPLOYEE_ID,
  name: "Sam Synthetic",
  job_role: "RN",
  department: "Ward 1",
  linked_user_id: null,
};

function detail(u: User = user()) {
  return http.get("*/v1/admin/users/:id", () =>
    HttpResponse.json({
      user: u,
      history: [
        {
          action: "user.change_role",
          old_value: "nurse",
          new_value: "hr",
          actor_id: null,
          at: "2026-01-02T10:00:00Z",
        },
      ],
    }),
  );
}

describe("admin users list", () => {
  it("lists users, sends filters and pages with the cursor", async () => {
    const seen: URLSearchParams[] = [];
    server.use(
      http.get("*/v1/admin/users", ({ request }) => {
        const params = new URL(request.url).searchParams;
        seen.push(params);
        return params.get("cursor")
          ? HttpResponse.json({
              items: [user({ id: "u2", display_name: "Second Person" })],
              next_cursor: null,
            })
          : HttpResponse.json({ items: [user()], next_cursor: "c1" });
      }),
    );
    renderAt("/admin", "admin");
    expect(
      await screen.findByRole("link", { name: "Pat Example" }),
    ).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Second Person")).toBeDefined();
    expect(seen.at(-1)?.get("cursor")).toBe("c1");

    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "nurse" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await screen.findByRole("link", { name: "Pat Example" });
    expect(seen.at(-1)?.get("role")).toBe("nurse");
  });

  it("shows an empty state", async () => {
    server.use(
      http.get("*/v1/admin/users", () =>
        HttpResponse.json({ items: [], next_cursor: null }),
      ),
    );
    renderAt("/admin", "admin");
    expect(await screen.findByText("No users match.")).toBeDefined();
  });

  it("is not shown to other roles", async () => {
    renderAt("/admin", "hr");
    expect(
      await screen.findByRole("heading", { name: "No access" }),
    ).toBeDefined();
  });
});

describe("add user", () => {
  it("requires an employee for a nurse, then invites with it", async () => {
    let body: unknown;
    let key: string | null = null;
    server.use(
      http.get("*/v1/admin/employee-directory", ({ request }) => {
        const params = new URL(request.url).searchParams;
        expect(params.get("q")).toBe("Sam");
        expect(params.get("unlinked_only")).toBe("true");
        return HttpResponse.json({ items: [ENTRY] });
      }),
      http.post("*/v1/admin/users", async ({ request }) => {
        body = await request.json();
        key = request.headers.get("Idempotency-Key");
        return HttpResponse.json(
          {
            id: USER_ID,
            status: "invited",
            invite_expires_at: "2026-02-01T00:00:00Z",
          },
          { status: 201 },
        );
      }),
      detail(user({ role: "nurse", status: "invited" })),
    );
    renderAt("/admin/users/new", "admin");
    fireEvent.change(await screen.findByLabelText("Email"), {
      target: { value: "new.nurse@example.test" },
    });
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: "New Nurse" },
    });
    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "nurse" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(
      await screen.findByText(
        "Choose the employee this nurse account belongs to.",
      ),
    ).toBeDefined();
    expect(body).toBeUndefined();

    fireEvent.change(screen.getByLabelText("Search employees by name"), {
      target: { value: "Sam" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Select Sam Synthetic" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Send invitation" }));

    expect(
      await screen.findByRole("heading", { name: "Pat Example" }),
    ).toBeDefined();
    expect(body).toEqual({
      email: "new.nurse@example.test",
      display_name: "New Nurse",
      role: "nurse",
      employee_id: EMPLOYEE_ID,
    });
    expect(key).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("shows a duplicate email error", async () => {
    server.use(http.post("*/v1/admin/users", () => problem(409, "duplicate")));
    renderAt("/admin/users/new", "admin");
    fireEvent.change(await screen.findByLabelText("Email"), {
      target: { value: "taken@example.test" },
    });
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: "Taken" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "A user with this email already exists.",
    );
  });
});

describe("user detail", () => {
  it("shows details and history in words", async () => {
    server.use(detail());
    renderAt(`/admin/users/${USER_ID}`, "admin");
    const history = await screen.findByRole("table");
    const cells = within(history)
      .getAllByRole("cell")
      .map((c) => c.textContent);
    expect(cells).toContain("Role changed");
    expect(cells).toContain("Nurse");
    expect(cells).toContain("System");
  });

  it("sends only the changed role with the version", async () => {
    let body: unknown;
    server.use(
      detail(),
      http.patch("*/v1/admin/users/:id", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(
          user({ role: "compliance_officer", version: 4 }),
        );
      }),
    );
    renderAt(`/admin/users/${USER_ID}`, "admin");
    fireEvent.change(await screen.findByLabelText("Role"), {
      target: { value: "compliance_officer" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await vi.waitFor(() => {
      expect(body).toBeDefined();
    });
    expect(body).toEqual({ version: 3, role: "compliance_officer" });
  });

  it("explains the last-admin refusal", async () => {
    server.use(
      detail(user({ role: "admin" })),
      http.patch("*/v1/admin/users/:id", () => problem(422, "last_admin")),
    );
    renderAt(`/admin/users/${USER_ID}`, "admin");
    fireEvent.change(await screen.findByLabelText("Role"), {
      target: { value: "hr" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This is the last active Admin. Add another Admin first.",
    );
  });

  it("needs a reason to deactivate", async () => {
    let body: unknown;
    server.use(
      detail(),
      http.post("*/v1/admin/users/:id/deactivate", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ status: "deactivated" });
      }),
    );
    renderAt(`/admin/users/${USER_ID}`, "admin");
    fireEvent.click(
      await screen.findByRole("button", { name: "Deactivate user" }),
    );
    expect(await screen.findByText("Give a reason.")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Reason for deactivating"), {
      target: { value: "Left the organisation" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Deactivate user" }));
    await vi.waitFor(() => {
      expect(body).toBeDefined();
    });
    expect(body).toEqual({ reason: "Left the organisation" });
  });

  it("offers reactivation for a deactivated user", async () => {
    server.use(detail(user({ status: "deactivated" })));
    renderAt(`/admin/users/${USER_ID}`, "admin");
    expect(
      await screen.findByRole("button", { name: "Reactivate user" }),
    ).toBeDefined();
    expect(
      screen.queryByRole("button", { name: "Deactivate user" }),
    ).toBeNull();
  });

  it("shows not found for an unknown user", async () => {
    server.use(
      http.get("*/v1/admin/users/:id", () => problem(404, "not_found")),
    );
    renderAt(`/admin/users/${USER_ID}`, "admin");
    expect(
      await screen.findByRole("heading", { name: "Page not found" }),
    ).toBeDefined();
  });
});
