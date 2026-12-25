// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntityNotOnBranch } from "./EntityNotOnBranch";
import { useCanonicalAssetRoute } from "@/modules/asset-info/useCanonicalAssetRoute";

const branch = vi.hoisted(() => ({
  activeEnvironment: null as { name: string } | null,
}));
vi.mock("@/modules/branches/ProjectBranchContext", () => ({
  useProjectBranch: () => branch,
}));

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  branch.activeEnvironment = null;
});

function Page({ loadedId, kind = "entities" }: { loadedId?: string; kind?: "entities" | "documents" | "files" | "tables" }) {
  const location = useLocation();
  const requestedId = location.pathname.split("/").at(-1);
  useCanonicalAssetRoute(kind, "p", requestedId, loadedId);
  return <output>{location.pathname + location.search + location.hash}</output>;
}

async function render(loadedId: string | undefined) {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p/entities/main?tab=facts#x"]}>
        <Routes>
          <Route
            path="/projects/:projectId/entities/:assetId"
            element={<Page loadedId={loadedId} />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
  return host.querySelector("output")!.textContent;
}

it("moves the page to the id the branch answered with, keeping its view", async () => {
  expect(await render("copy")).toBe("/projects/p/entities/copy?tab=facts#x");
});

it.each(["documents", "files", "tables"] as const)(
  "moves a %s tab to the visible ID without losing its view",
  async (kind) => {
    await act(async () => root.render(
      <MemoryRouter initialEntries={[`/projects/p/${kind}/main?tab=details#evidence`]}>
        <Routes><Route path={`/projects/:projectId/${kind}/:assetId`} element={<Page kind={kind} loadedId="copy" />} /></Routes>
      </MemoryRouter>,
    ));
    expect(host.querySelector("output")!.textContent).toBe(`/projects/p/${kind}/copy?tab=details#evidence`);
  },
);

it("stays put when the answer is the requested record or not loaded yet", async () => {
  expect(await render("main")).toBe("/projects/p/entities/main?tab=facts#x");
  expect(await render(undefined)).toBe("/projects/p/entities/main?tab=facts#x");
});

it("names the branch that does not hold the record", async () => {
  branch.activeEnvironment = { name: "Opportunity app rebuild" };
  await act(async () => root.render(<EntityNotOnBranch />));
  expect(host.querySelector('[role="status"]')?.textContent).toBe(
    "This record isn't on Opportunity app rebuild",
  );
});

it("names Main when Main does not hold the record", async () => {
  await act(async () => root.render(<EntityNotOnBranch />));
  expect(host.querySelector('[role="status"]')?.textContent).toBe(
    "This record isn't on Main",
  );
});
