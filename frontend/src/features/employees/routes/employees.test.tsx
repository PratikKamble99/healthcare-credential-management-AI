import { fireEvent, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { problem, renderAt } from "../../../test/render";
import { server } from "../../../test/setup";
import type { Employee } from "../api/employees";

const EMPLOYEE_ID = "00000000-0000-4000-8000-0000000000e1";

const EMPLOYEE: Employee = {
  id: EMPLOYEE_ID,
  first_name: "Sam",
  last_name: "Synthetic",
  email: "sam.synthetic@example.test",
  phone: null,
  job_role: "RN",
  department: "Ward 1",
  npi: null,
  hire_date: "2026-01-05",
  status: "onboarding",
  version: 1,
};

function listOf(...names: string[]) {
  return http.get("*/v1/employees", () =>
    HttpResponse.json({
      items: names.map((name, i) => ({
        id: `${EMPLOYEE_ID.slice(0, -1)}${String(i)}`,
        name,
        job_role: "RN",
        department: null,
        status: "active",
        compliance_status: null,
      })),
      next_cursor: null,
    }),
  );
}

function detail() {
  return http.get("*/v1/employees/:id", () =>
    HttpResponse.json({
      employee: EMPLOYEE,
      credentials: [
        {
          credential_id: "00000000-0000-4000-8000-0000000000c1",
          credential_type: "rn_license",
          issuing_state: "TX",
          expiry_date: "2027-01-31",
          status: "verified",
          days_to_expiry: 30,
        },
      ],
      missing_credentials: ["bls_certification"],
    }),
  );
}

describe("employee list", () => {
  it("lets HR onboard and sends filters", async () => {
    const seen: URLSearchParams[] = [];
    server.use(
      http.get("*/v1/employees", ({ request }) => {
        seen.push(new URL(request.url).searchParams);
        return HttpResponse.json({
          items: [
            {
              id: EMPLOYEE_ID,
              name: "Sam Synthetic",
              job_role: "RN",
              department: null,
              status: "active",
              compliance_status: null,
            },
          ],
          next_cursor: null,
        });
      }),
    );
    renderAt("/hr", "hr");
    expect(
      await screen.findByRole("link", { name: "Sam Synthetic" }),
    ).toBeDefined();
    expect(
      screen.getByRole("link", { name: "Onboard employee" }),
    ).toBeDefined();

    fireEvent.change(screen.getByLabelText("Job role"), {
      target: { value: " RN " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await vi.waitFor(() => {
      expect(seen.at(-1)?.get("job_role")).toBe("RN");
    });
  });

  it("is read-only for the Compliance Officer", async () => {
    server.use(listOf("Sam Synthetic"));
    renderAt("/compliance", "compliance_officer");
    await screen.findByRole("link", { name: "Sam Synthetic" });
    expect(screen.queryByRole("link", { name: "Onboard employee" })).toBeNull();
  });

  it("has no onboarding route for the Compliance Officer", async () => {
    // "new" is read as an employee ID; the API refuses it, so the page is not found.
    server.use(
      http.get("*/v1/employees/:id", () => problem(422, "validation_failed")),
    );
    renderAt("/compliance/employees/new", "compliance_officer");
    expect(
      await screen.findByRole("heading", { name: "Page not found" }),
    ).toBeDefined();
  });

  it("shows an empty state", async () => {
    server.use(listOf());
    renderAt("/hr", "hr");
    expect(await screen.findByText("No employees match.")).toBeDefined();
  });
});

describe("employee detail", () => {
  it("shows credentials and what is missing", async () => {
    server.use(detail());
    renderAt(`/hr/employees/${EMPLOYEE_ID}`, "hr");
    expect(
      await screen.findByRole("heading", { name: "Sam Synthetic" }),
    ).toBeDefined();
    const missing = screen.getByRole("region", {
      name: "Missing credentials",
    });
    expect(within(missing).getByText("Bls certification")).toBeDefined();
    const cells = within(screen.getByRole("region", { name: "Credentials" }))
      .getAllByRole("cell")
      .map((cell) => cell.textContent);
    expect(cells).toEqual([
      "Rn license",
      "TX",
      "2027-01-31",
      "In 30 days",
      "Verified",
    ]);
  });

  it("shows not found for an unknown employee", async () => {
    server.use(http.get("*/v1/employees/:id", () => problem(404, "not_found")));
    renderAt(`/hr/employees/${EMPLOYEE_ID}`, "hr");
    expect(
      await screen.findByRole("heading", { name: "Page not found" }),
    ).toBeDefined();
  });
});

describe("onboarding", () => {
  function fill(label: string, value: string) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }

  it("validates, creates, then opens the new record", async () => {
    let body: unknown;
    server.use(
      http.post("*/v1/employees", async ({ request }) => {
        body = await request.json();
        expect(request.headers.get("Idempotency-Key")).toMatch(
          /^[0-9a-f-]{36}$/,
        );
        return HttpResponse.json(
          { id: EMPLOYEE_ID, status: "onboarding", version: 1 },
          { status: 201 },
        );
      }),
      detail(),
    );
    renderAt("/hr/employees/new", "hr");
    fireEvent.click(
      await screen.findByRole("button", { name: "Create employee" }),
    );
    expect(await screen.findAllByText("Required.")).toHaveLength(3);

    fill("First name", "Sam");
    fill("Last name", "Synthetic");
    fill("Email", "sam.synthetic@example.test");
    fill("Job role", "RN");
    fill("NPI (optional)", "123");
    fireEvent.click(screen.getByRole("button", { name: "Create employee" }));
    expect(await screen.findByText("An NPI is 10 digits.")).toBeDefined();

    fill("NPI (optional)", "");
    fireEvent.click(screen.getByRole("button", { name: "Create employee" }));
    expect(
      await screen.findByRole("heading", { name: "Missing credentials" }),
    ).toBeDefined();
    expect(body).toEqual({
      first_name: "Sam",
      last_name: "Synthetic",
      email: "sam.synthetic@example.test",
      phone: null,
      job_role: "RN",
      department: null,
      hire_date: null,
      npi: null,
    });
  });

  it("explains a duplicate email", async () => {
    server.use(http.post("*/v1/employees", () => problem(409, "duplicate")));
    renderAt("/hr/employees/new", "hr");
    await screen.findByRole("button", { name: "Create employee" });
    fill("First name", "Sam");
    fill("Last name", "Synthetic");
    fill("Email", "taken@example.test");
    fill("Job role", "RN");
    fireEvent.click(screen.getByRole("button", { name: "Create employee" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "An employee with this email already exists.",
    );
  });
});
