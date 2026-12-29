// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";

import { MyAppVersions } from "./MyAppVersions";

const api = vi.hoisted(() => ({ myAppVersions: vi.fn() }));
vi.mock("./api", () => ({ libraryApi: api }));

async function show() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  await act(async () =>
    createRoot(host).render(
      <MemoryRouter>
        <MyAppVersions projectId="p1" revision={0} />
      </MemoryRouter>,
    ),
  );
  return host;
}

it("opens the app on the branch it was changed on", async () => {
  api.myAppVersions.mockResolvedValue([
    {
      app_id: "a1",
      name: "Pace board",
      branch_id: "b1",
      branch_name: "Show pace by quarter",
      updated_at: "2026-12-28T12:00:00Z",
    },
  ]);
  const link = (await show()).querySelector("a")!;
  expect(link.getAttribute("href")).toBe("/projects/p1/apps/a1/run?branch=b1");
  expect(link.textContent).toContain("Show pace by quarter");
});

it("takes no room when there are none", async () => {
  api.myAppVersions.mockResolvedValue([]);
  expect((await show()).innerHTML).toBe("");
});
