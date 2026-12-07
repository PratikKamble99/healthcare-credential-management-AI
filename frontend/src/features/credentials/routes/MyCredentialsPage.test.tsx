import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { problem, renderAt } from "../../../test/render";
import { server } from "../../../test/setup";

describe("my credentials", () => {
  it("lists the nurse's credentials with status and time to expiry", async () => {
    server.use(
      http.get("*/v1/me/credentials", () =>
        HttpResponse.json({
          items: [
            {
              credential_id: "00000000-0000-4000-8000-0000000000c1",
              credential_type: "bls_certification",
              issuing_state: null,
              expiry_date: "2026-12-01",
              status: "expired",
              days_to_expiry: -6,
            },
            {
              credential_id: "00000000-0000-4000-8000-0000000000c2",
              credential_type: "rn_license",
              issuing_state: "TX",
              expiry_date: null,
              status: "needs_review",
              days_to_expiry: null,
            },
          ],
        }),
      ),
    );
    renderAt("/nurse", "nurse");
    const rows = await screen.findAllByRole("row");
    expect(rows.slice(1).map((row) => row.textContent)).toEqual([
      "Bls certification—2026-12-016 days agoExpired",
      "Rn licenseTX——Needs review",
    ]);
  });

  it("shows an empty state", async () => {
    server.use(
      http.get("*/v1/me/credentials", () => HttpResponse.json({ items: [] })),
    );
    renderAt("/nurse", "nurse");
    expect(await screen.findByText("No credentials on file.")).toBeDefined();
  });

  it("shows an error with retry", async () => {
    server.use(
      http.get("*/v1/me/credentials", () => problem(500, "internal_error")),
    );
    renderAt("/nurse", "nurse");
    expect(await screen.findByRole("alert")).toBeDefined();
  });

  it("is not shown to other roles", async () => {
    renderAt("/nurse", "hr");
    expect(
      await screen.findByRole("heading", { name: "No access" }),
    ).toBeDefined();
  });
});
