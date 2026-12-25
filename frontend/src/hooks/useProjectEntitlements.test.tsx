// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProjectNavigation } from "@/components/layout/ProjectNavigation";
import { publishAuthBoundary } from "@/lib/authBoundary";
import { useProjectEntitlements } from "./useProjectEntitlements";

const network = vi.fn<typeof fetch>();
vi.mock("@/modules/setup/useProjectSetup", () => ({
  useProjectSetup: () => ({ setup: null }),
}));
vi.mock("@/modules/ontology-studio/useOpenProjectStudio", () => ({
  useOpenProjectStudio: () => vi.fn(),
}));

const host = document.createElement("div");
const root = createRoot(host);
const observations: { projectId: string; member: boolean }[] = [];
function ObserveAccess({ projectId }: { projectId: string }) {
  const access = useProjectEntitlements(projectId);
  observations.push({ projectId, member: access.has("project.member.manage") });
  return null;
}
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", network);
});
afterEach(async () => {
  await act(async () => root.render(null));
  network.mockReset();
  observations.length = 0;
  vi.unstubAllGlobals();
});
async function render(projectId = "project-a", observe = false) {
  await act(async () =>
    root.render(
      <MemoryRouter>
        {observe && <ObserveAccess projectId={projectId} />}
        <ProjectNavigation projectId={projectId} collapsed={false} />
      </MemoryRouter>,
    ),
  );
}

it("keeps all destinations closed until a failed access check is retried successfully", async () => {
  network.mockResolvedValueOnce(
    Response.json({ detail: "Project access unavailable" }, { status: 503 }),
  );
  await render();
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(
    "Project access unavailable",
  );
  expect(host.textContent).not.toContain("Data Map");
  expect(host.textContent).not.toContain("Members");
  network.mockResolvedValueOnce(
    Response.json({
      project_id: "project-a",
      capabilities: ["project.member.manage", "agent.use"],
      role_keys: ["editor"],
      source: "project",
    }),
  );
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toContain("Data Map");
  expect(host.textContent).toContain("Members");
  expect(network).toHaveBeenCalledTimes(2);
});

it("does not reuse another project's capabilities while its own check is pending", async () => {
  network.mockResolvedValueOnce(
    Response.json({
      project_id: "project-a",
      capabilities: ["project.member.manage"],
    }),
  );
  await render("project-a", true);
  expect(host.textContent).toContain("Members");
  let resolve!: (value: Response) => void;
  network.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  await render("project-b", true);
  expect(host.textContent).toContain("Checking project access");
  expect(host.textContent).not.toContain("Members");
  const nextProject = observations.filter(
    (row) => row.projectId === "project-b",
  );
  expect(nextProject.length).toBeGreaterThan(0);
  expect(nextProject.every((row) => !row.member)).toBe(true);
  await act(async () =>
    resolve(
      Response.json({ project_id: "project-b", capabilities: ["agent.use"] }),
    ),
  );
  expect(host.textContent).not.toContain("Members");
  expect(host.textContent).toContain("Data Map");
});

it("uses the normal principal-scoped request coalescing for simultaneous access readers", async () => {
  let resolve!: (value: Response) => void;
  network.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  await act(async () =>
    root.render(
      <MemoryRouter>
        <ProjectNavigation projectId="project-a" collapsed={false} />
        <ProjectNavigation projectId="project-a" collapsed={false} />
      </MemoryRouter>,
    ),
  );
  expect(network).toHaveBeenCalledTimes(1);
  await act(async () =>
    resolve(Response.json({ project_id: "project-a", capabilities: [] })),
  );
  expect(host.querySelectorAll('[aria-label="Library"]')).toHaveLength(2);
});

it("does not share an unfinished access response across a verified identity change", async () => {
  let oldResponse!: (value: Response) => void;
  network.mockImplementationOnce(
    () =>
      new Promise((done) => {
        oldResponse = done;
      }),
  );
  await render();
  await act(async () => root.render(null));
  publishAuthBoundary(false);
  publishAuthBoundary(true);
  network.mockResolvedValueOnce(
    Response.json({ project_id: "project-a", capabilities: ["agent.use"] }),
  );
  await render();
  expect(network).toHaveBeenCalledTimes(2);
  await act(async () =>
    oldResponse(
      Response.json({
        project_id: "project-a",
        capabilities: ["project.member.manage"],
      }),
    ),
  );
  expect(host.textContent).not.toContain("Members");
  expect(host.textContent).toContain("Data Map");
});

it("starts a later reader from the answer already loaded for the same identity, then revalidates", async () => {
  network.mockResolvedValueOnce(
    Response.json({
      project_id: "project-a",
      capabilities: ["project.member.manage"],
    }),
  );
  await render("project-a", true);
  await act(async () => root.render(null));
  observations.length = 0;
  let resolve!: (value: Response) => void;
  network.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  await render("project-a", true);
  // The first render already has the capability: no "checking" state.
  expect(observations[0]).toEqual({ projectId: "project-a", member: true });
  expect(host.textContent).not.toContain("Checking project access");
  await act(async () =>
    resolve(Response.json({ project_id: "project-a", capabilities: [] })),
  );
  expect(network).toHaveBeenCalledTimes(2);
  expect(host.textContent).not.toContain("Members");
});

it("does not start from an answer loaded before an identity change", async () => {
  network.mockResolvedValueOnce(
    Response.json({
      project_id: "project-a",
      capabilities: ["project.member.manage"],
    }),
  );
  await render("project-a", true);
  await act(async () => root.render(null));
  publishAuthBoundary(false);
  publishAuthBoundary(true);
  observations.length = 0;
  network.mockImplementationOnce(() => new Promise(() => {}));
  await render("project-a", true);
  expect(observations.every((row) => !row.member)).toBe(true);
  expect(host.textContent).toContain("Checking project access");
});

it("forgets a loaded answer once a later check for the same identity fails", async () => {
  // Start from a fresh request identity so no earlier unfinished read is shared.
  publishAuthBoundary(false);
  publishAuthBoundary(true);
  network.mockResolvedValueOnce(
    Response.json({
      project_id: "project-a",
      capabilities: ["project.member.manage"],
    }),
  );
  await render("project-a", true);
  await act(async () => root.render(null));
  network.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await render("project-a", true);
  await act(async () => root.render(null));
  observations.length = 0;
  network.mockImplementationOnce(() => new Promise(() => {}));
  await render("project-a", true);
  expect(observations.every((row) => !row.member)).toBe(true);
  expect(host.textContent).toContain("Checking project access");
});
