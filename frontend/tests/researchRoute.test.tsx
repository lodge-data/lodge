// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ResearchRoute } from "@/pages/ResearchRoute";

const entitlements = vi.hoisted(() => ({
  value: {
    loading: false,
    error: null as Error | null,
    capabilities: new Set<string>(),
    retry: () => {},
  },
}));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: (projectId: string | null) => ({
    ...entitlements.value,
    loading: projectId ? entitlements.value.loading : false,
    has: (capability: string) =>
      entitlements.value.capabilities.has(capability),
  }),
}));
vi.mock("@/appRouteComponents", () => ({
  ResearchView: () => <p>Workbench</p>,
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
});

function Address() {
  const location = useLocation();
  return <output>{location.pathname + location.search + location.hash}</output>;
}
async function visit(path: string, capabilities: string[], loading = false) {
  entitlements.value = {
    loading,
    error: null,
    capabilities: new Set(capabilities),
    retry: () => {},
  };
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <Address />
        <Routes>
          <Route
            path="/projects/:projectId/research"
            element={<ResearchRoute />}
          />
          <Route
            path="/projects/:projectId/apps/:appId/run"
            element={<p>App page</p>}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}

it("keeps an app in the project tab for members with the agent workspace", async () => {
  await visit("/projects/p/research?workspace_kind=app&workspace_id=a", [
    "app.read",
    "agent.use",
  ]);
  expect(host.textContent).toContain("Workbench");
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/research?workspace_kind=app&workspace_id=a",
  );
});

it("sends app-only members to the app's own page, keeping the locator", async () => {
  await visit("/projects/p/research?workspace_kind=app&workspace_id=a#case", [
    "app.read",
  ]);
  expect(host.textContent).toContain("App page");
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/apps/a/run#case",
  );
});

it("waits for the access check before deciding", async () => {
  await visit(
    "/projects/p/research?workspace_kind=app&workspace_id=a",
    [],
    true,
  );
  expect(host.textContent).toContain("Checking project access");
});

it("never checks access for non-app workspaces", async () => {
  await visit("/projects/p/research?workspace_kind=network&workspace_id=w", []);
  expect(host.textContent).toContain("Workbench");
});
