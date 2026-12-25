import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { ProjectLayout } from "./ProjectLayout";

let agent = false;
let loading = false;
let error: Error | null = null;
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({ has: () => agent, loading, error, retry: vi.fn() }),
}));
vi.mock("@/modules/library-tabs/assetPagePaths", () => ({ assetPageTab: () => ({}) }));

function render() {
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={["/projects/p/workspace"]}>
      <Routes><Route element={<ProjectLayout />}><Route path="/projects/:projectId/workspace" element={<p>Project library</p>} /></Route></Routes>
    </MemoryRouter>,
  );
}

it("opens the project library without requiring agent access", () => {
  agent = false; loading = false; error = null;
  expect(render()).toContain("Project library");
});

it("waits for access to resolve before redirecting or rendering the page", () => {
  loading = true;
  expect(render()).toContain("Checking project access");
  expect(render()).not.toContain("Project library");
  loading = false; error = new Error("Access check failed");
  expect(render()).toContain("Access check failed");
  expect(render()).toContain("Retry");
});

it("keeps the agent workbench redirect for users with agent access", () => {
  agent = true; loading = false; error = null;
  expect(render()).not.toContain("Project library");
});
