import { fireEvent, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { problem, renderAt } from "../../../test/render";
import { server } from "../../../test/setup";

const PATH = "*/v1/job-roles/:jobRole/required-credentials";
const RN = "/compliance/required-credentials/Registered%20Nurse";

describe("job roles", () => {
  it("lists job roles with their requirement counts", async () => {
    server.use(
      http.get("*/v1/job-roles", () =>
        HttpResponse.json({
          items: [
            { job_role: "Porter", requirement_count: 0 },
            { job_role: "Registered Nurse", requirement_count: 2 },
          ],
        }),
      ),
    );
    renderAt("/compliance/required-credentials", "compliance_officer");
    const link = await screen.findByRole("link", { name: "Registered Nurse" });
    expect(link.getAttribute("href")).toBe(
      "/compliance/required-credentials/Registered%20Nurse",
    );
    expect(screen.getAllByRole("row")[2]?.textContent).toBe(
      "Registered Nurse2",
    );
  });

  it("is not shown to HR", async () => {
    renderAt("/compliance/required-credentials", "hr");
    expect(
      await screen.findByRole("heading", { name: "No access" }),
    ).toBeDefined();
  });
});

describe("a job role's required credentials", () => {
  it("keeps registry flags and sends the whole list", async () => {
    let body: unknown;
    let jobRole: unknown;
    server.use(
      http.get(PATH, () =>
        HttpResponse.json({
          items: [
            { credential_type: "bls_certification", registry_check: false },
            { credential_type: "rn_license", registry_check: true },
          ],
        }),
      ),
      http.put(PATH, async ({ request, params }) => {
        body = await request.json();
        jobRole = params.jobRole;
        return HttpResponse.json(body as object);
      }),
    );
    renderAt(RN, "compliance_officer");
    expect(
      await screen.findByRole("heading", { name: "Registered Nurse" }),
    ).toBeDefined();
    const boxes = await screen.findAllByRole("checkbox", {
      name: "Check government registry",
    });
    expect(boxes.map((box) => (box as HTMLInputElement).checked)).toEqual([
      false,
      true,
    ]);

    fireEvent.click(
      screen.getByRole("button", { name: "Remove credential 1" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Add credential" }));
    fireEvent.change(screen.getByLabelText("Credential 2"), {
      target: { value: "acls_certification" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save list" }));

    expect(await screen.findByText("Saved.")).toBeDefined();
    expect(jobRole).toBe("Registered Nurse");
    expect(body).toEqual({
      items: [
        { credential_type: "rn_license", registry_check: true },
        { credential_type: "acls_certification", registry_check: false },
      ],
    });
  });

  it("treats a job role with no requirements as an empty list", async () => {
    server.use(http.get(PATH, () => problem(404, "not_found")));
    renderAt(RN, "compliance_officer");
    expect(
      await screen.findByText("This job role requires no credentials."),
    ).toBeDefined();
  });

  it("refuses bad and duplicate credential types before sending", async () => {
    const put = vi.fn();
    server.use(
      http.get(PATH, () =>
        HttpResponse.json({
          items: [{ credential_type: "rn_license", registry_check: false }],
        }),
      ),
      http.put(PATH, () => {
        put();
        return HttpResponse.json({ items: [] });
      }),
    );
    renderAt(RN, "compliance_officer");
    fireEvent.click(
      await screen.findByRole("button", { name: "Add credential" }),
    );
    fireEvent.change(screen.getByLabelText("Credential 2"), {
      target: { value: "rn_license" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add credential" }));
    fireEvent.change(screen.getByLabelText("Credential 3"), {
      target: { value: "RN License" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save list" }));

    expect(
      await screen.findByText("This credential is already in the list."),
    ).toBeDefined();
    expect(
      screen.getByText(
        "Use lowercase letters, digits and _ (for example rn_license).",
      ),
    ).toBeDefined();
    expect(put).not.toHaveBeenCalled();
  });
});
