// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { RequireAuth } from "@/components/layout/RequireAuth";
import { afterEach, expect, it, vi } from "vitest";
import {
  getApiEnvironmentContext,
  setApiEnvironmentContext,
} from "@/api/client";
import { ProjectBranchProvider } from "./ProjectBranchProvider";
import { branchApi, type ProjectBranch } from "./api";

const project = "00000000-0000-4000-8000-000000000001";
const workspace = "00000000-0000-4000-8000-000000000002";
const branch = "00000000-0000-4000-8000-000000000003";
const otherBranch = "00000000-0000-4000-8000-000000000004";
const rights = vi.hoisted(() => ({ read: true, write: false, signedIn: true }));
vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({
    projects: [{ id: project, tenant_id: "tenant-one", name: "One" }],
    loading: false,
    refresh: vi.fn(),
  }),
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({
    user: rights.signedIn ? { user_id: "user" } : null,
    loading: false,
  }),
}));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: (capability: string) =>
      capability === "branch.read" ? rights.read : rights.write,
    loading: false,
  }),
}));
vi.mock("@/components/layout/LodgeLoadingScreen", () => ({
  LodgeLoadingScreen: () => <span>Loading</span>,
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: ReturnType<typeof createRoot> | undefined;
let host: HTMLDivElement;
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  localStorage.clear();
  setApiEnvironmentContext(null);
  rights.read = true;
  rights.write = false;
  rights.signedIn = true;
  vi.restoreAllMocks();
});

async function mount(
  query: string,
  available = [branch],
  branchProject = project,
  branchStatus = "active",
) {
  vi.spyOn(branchApi, "list").mockResolvedValue(
    available.map(
      (id) =>
        ({
          id,
          project_id: branchProject,
          name: "Test",
          status: branchStatus,
        }) as ProjectBranch,
    ),
  );
  const seen: Array<string | null | undefined> = [];
  function App() {
    const navigate = useNavigate();
    useEffect(() => {
      seen.push(getApiEnvironmentContext()?.environmentId);
    }, []);
    return (
      <button
        onClick={() =>
          navigate(
            `/projects/${project}/apps/${workspace}/run?branch=${otherBranch}`,
          )
        }
      >
        Preview
      </button>
    );
  }
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () =>
    root!.render(
      <MemoryRouter
        initialEntries={[`/projects/${project}/apps/${workspace}/run?${query}`]}
      >
        <ProjectBranchProvider>
          <App />
        </ProjectBranchProvider>
      </MemoryRouter>,
    ),
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 60));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 60));
  });
  return seen;
}

it("opens the requested test version without changing the saved selection", async () => {
  localStorage.setItem(`lodge.projectBranch.${project}`, otherBranch);
  const seen = await mount(`branch=${branch}`);
  expect(seen).toEqual([branch]);
  expect(localStorage.getItem(`lodge.projectBranch.${project}`)).toBe(
    otherBranch,
  );
});

it("opens live explicitly even when a test branch was selected", async () => {
  localStorage.setItem(`lodge.projectBranch.${project}`, otherBranch);
  const seen = await mount("branch=main");
  expect(seen).toEqual([null]);
  expect(localStorage.getItem(`lodge.projectBranch.${project}`)).toBe(
    otherBranch,
  );
});

it.each([
  "branch=not-a-uuid",
  `branch=${otherBranch}`,
  "branch=",
  `branch=${branch}&branch=main`,
])(
  "does not open a different version when the link is unavailable: %s",
  async (query) => {
    const seen = await mount(query);
    expect(seen).toEqual([]);
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(
      "unavailable",
    );
  },
);

it("does not open a test version without branch-read access", async () => {
  rights.read = false;
  const seen = await mount(`branch=${branch}`);
  expect(seen).toEqual([]);
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("access");
});

it("does not mount the old version while switching links in the same project", async () => {
  const seen = await mount(`branch=${branch}`, [branch, otherBranch]);
  await act(async () => {
    host.querySelector("button")!.click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 60));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 60));
  });
  expect(seen).toEqual([branch, otherBranch]);
});

it("does not fall back to Main when a branch belongs to another project", async () => {
  const seen = await mount(`branch=${branch}`, [branch], otherBranch);
  expect(seen).toEqual([]);
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(
    "unavailable",
  );
});

it("sends a signed-out viewer to sign-in rather than showing an access error", async () => {
  rights.signedIn = false;
  rights.read = false;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () =>
    root!.render(
      <MemoryRouter
        initialEntries={[
          `/projects/${project}/apps/${workspace}/run?branch=${branch}`,
        ]}
      >
        <ProjectBranchProvider>
          <Routes>
            <Route path="/login" element={<span>Sign in</span>} />
            <Route
              path="/projects/:projectId/apps/:workspaceId/run"
              element={
                <RequireAuth>
                  <span>App</span>
                </RequireAuth>
              }
            />
          </Routes>
        </ProjectBranchProvider>
      </MemoryRouter>,
    ),
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 60));
  });
  expect(host.textContent).toContain("Sign in");
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it("does not open a test version while it is closing", async () => {
  const seen = await mount(`branch=${branch}`, [branch], project, "merging");
  expect(seen).toEqual([]);
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(
    "unavailable",
  );
});
