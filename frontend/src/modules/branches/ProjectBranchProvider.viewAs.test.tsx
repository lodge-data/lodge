// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import {
  getApiEnvironmentContext,
  setApiEnvironmentContext,
} from "@/api/client";
import { setViewAs } from "@/api/viewAs";
import { branchApi, type ProjectBranch } from "./api";
import { useProjectBranch } from "./ProjectBranchContext";
import { ProjectBranchProvider } from "./ProjectBranchProvider";

const project = "00000000-0000-4000-8000-000000000001";
const workspace = "00000000-0000-4000-8000-000000000002";
const branch = "00000000-0000-4000-8000-000000000003";
const other = "00000000-0000-4000-8000-000000000004";
const saved = `lodge.projectBranch.${project}`;
const rights = vi.hoisted(() => ({ read: true }));
vi.mock("@/hooks/useActiveProject", () => {
  const value = {
    projects: [
      {
        id: "00000000-0000-4000-8000-000000000001",
        tenant_id: "tenant-one",
        name: "One",
      },
    ],
    loading: false,
    refresh: vi.fn(),
  };
  return { useActiveProject: () => value };
});
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { user_id: "user" }, loading: false }),
}));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: (capability: string) => capability === "branch.read" && rights.read,
    loading: false,
  }),
}));
vi.mock("@/components/layout/LodgeLoadingScreen", () => ({
  LodgeLoadingScreen: () => <span>Loading</span>,
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: ReturnType<typeof createRoot> | undefined;
let host: HTMLDivElement;

beforeEach(() => {
  localStorage.setItem(saved, branch);
  vi.spyOn(branchApi, "list").mockResolvedValue(
    [branch, other].map(
      (id) =>
        ({
          id,
          project_id: project,
          name: id,
          status: "active",
        }) as ProjectBranch,
    ),
  );
});
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  localStorage.clear();
  sessionStorage.clear();
  setViewAs(null);
  setApiEnvironmentContext(null);
  rights.read = true;
  vi.restoreAllMocks();
});

const viewAs = () =>
  setViewAs({
    token: "t",
    sessionId: "s1",
    projectId: project,
    tenantId: null,
    label: "Theo Harlan",
    withheld: 0,
  });

const settle = async () => {
  for (let i = 0; i < 2; i++)
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
    });
};

function Page() {
  const { viewBranch } = useProjectBranch();
  const { search } = useLocation();
  return (
    <>
      <output>{search}</output>
      <button onClick={() => viewBranch(other)}>Other</button>
      <button onClick={() => viewBranch(null)}>Main</button>
    </>
  );
}

async function mount(path = `/projects/${project}`) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () =>
    root!.render(
      <MemoryRouter initialEntries={[path]}>
        <ProjectBranchProvider>
          <Page />
        </ProjectBranchProvider>
      </MemoryRouter>,
    ),
  );
  await settle();
}

const press = async (name: string) => {
  await act(async () => {
    [...host.querySelectorAll("button")]
      .find((button) => button.textContent === name)!
      .click();
  });
  await settle();
};
const shown = () => getApiEnvironmentContext()?.environmentId;

it("keeps a reader on Main outside a view-as session", async () => {
  await mount();
  expect(shown()).toBeNull();
});

it("opens on the administrator's branch and keeps its own choice", async () => {
  viewAs();
  await mount();
  expect(shown()).toBe(branch);

  await press("Other");
  expect(shown()).toBe(other);
  expect(localStorage.getItem(saved)).toBe(branch);

  await press("Main");
  expect(shown()).toBeNull();
  await act(async () => root!.unmount());
  host.remove();
  await mount();
  expect(shown()).toBeNull();
  expect(localStorage.getItem(saved)).toBe(branch);
});

it("shows Main when the viewed person may not read branches", async () => {
  rights.read = false;
  viewAs();
  await mount();
  expect(shown()).toBeNull();
  expect(branchApi.list).not.toHaveBeenCalled();
});

it("changes the version in an app's test link", async () => {
  viewAs();
  await mount(`/projects/${project}/apps/${workspace}/run?branch=${branch}`);
  await press("Other");
  expect(shown()).toBe(other);
  expect(host.querySelector("output")?.textContent).toBe(`?branch=${other}`);
  await press("Main");
  expect(shown()).toBeNull();
});
