// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProjectEntryRedirect, ProjectLayout } from "./ProjectLayout";

let agent = true;
let loading = false;
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: () => agent,
    loading,
    error: null,
    retry: vi.fn(),
  }),
}));

function Where() {
  const location = useLocation();
  return <output>{location.pathname + location.search + location.hash}</output>;
}
let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
});
async function enter(path: string) {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route element={<ProjectLayout />}>
            <Route
              path="/projects/:projectId"
              element={<ProjectEntryRedirect />}
            />
            <Route path="/projects/:projectId/research" element={<Where />} />
            <Route path="/projects/:projectId/workspace" element={<Where />} />
            <Route path="/projects/:projectId/start" element={<Where />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    ),
  );
  return host.querySelector("output")?.textContent ?? host.textContent;
}

it("resumes the workbench without naming a page, so its own tabs restore", async () => {
  agent = true;
  loading = false;
  expect(await enter("/projects/p?conversation=c#locator=x")).toBe(
    "/projects/p/research?conversation=c#locator=x",
  );
});
it("sends members without the agent workspace to the Library page", async () => {
  agent = false;
  loading = false;
  expect(await enter("/projects/p")).toBe("/projects/p/workspace");
});
it("waits for project access before choosing", async () => {
  loading = true;
  expect(await enter("/projects/p")).toContain("Checking project access");
});

it("opens a new organization's first-login link on the Start from an app page", async () => {
  agent = true;
  loading = false;
  expect(await enter("/projects/p/start")).toBe(
    `/projects/p/research?page=${encodeURIComponent("/projects/p/start")}`,
  );
});
it("renders the Start from an app page directly without the agent workspace", async () => {
  agent = false;
  loading = false;
  expect(await enter("/projects/p/start")).toBe("/projects/p/start");
});
