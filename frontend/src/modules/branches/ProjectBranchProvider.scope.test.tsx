// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import {
  apiFetch,
  getApiEnvironmentContext,
  setApiEnvironmentContext,
} from "@/api/client";
import { AGENT_BRANCH_CHECKOUT_EVENT } from "@/hooks/researchStreamPump";
import { ProjectBranchProvider } from "./ProjectBranchProvider";

const projects = vi.hoisted(() => [
  {
    id: "00000000-0000-4000-8000-000000000001",
    tenant_id: "tenant-one",
    name: "One",
  },
  {
    id: "00000000-0000-4000-8000-000000000002",
    tenant_id: "tenant-two",
    name: "Two",
  },
]);
vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({ projects, loading: false, refresh: vi.fn() }),
}));
const entitlements = vi.hoisted(() => ({ loading: false, canManage: false }));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { user_id: "user" }, loading: false }),
}));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: () => entitlements.canManage,
    loading: entitlements.loading,
  }),
}));
vi.mock("@/components/layout/LodgeLoadingScreen", () => ({
  LodgeLoadingScreen: () => <span>Loading</span>,
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: ReturnType<typeof createRoot> | undefined;
let host: HTMLDivElement | undefined;
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  setApiEnvironmentContext(null);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  entitlements.loading = false;
  entitlements.canManage = false;
});

it("sets Main's tenant before workspace reads and replaces it on project navigation", async () => {
  const requests: Headers[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url, init) => {
      requests.push(new Headers(init.headers));
      return new Response("{}", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  function Workspace() {
    useEffect(() => {
      void apiFetch("/ontology-workspaces/private");
    }, []);
    return <span>Workspace</span>;
  }
  function Shell() {
    const navigate = useNavigate();
    return (
      <>
        <button
          onClick={() => navigate(`/projects/${projects[1].id}/workspace`)}
        >
          Switch project
        </button>
        <ProjectBranchProvider>
          <Workspace />
        </ProjectBranchProvider>
      </>
    );
  }
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () =>
    root!.render(
      <MemoryRouter initialEntries={[`/projects/${projects[0].id}/workspace`]}>
        <Shell />
      </MemoryRouter>,
    ),
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  expect(requests).toHaveLength(1);
  expect(requests[0].get("X-Tenant-Id")).toBe("tenant-one");
  expect(requests[0].has("X-Lodge-Branch-Id")).toBe(false);
  await act(async () => host!.querySelector("button")!.click());
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  expect(requests).toHaveLength(2);
  expect(requests[1].get("X-Tenant-Id")).toBe("tenant-two");
  expect(getApiEnvironmentContext()?.projectId).toBe(projects[1].id);
});

it("mounts the workspace once after delayed capabilities and branch selection resolve", async () => {
  const { branchApi } = await import("./api");
  let resolveBranches!: (value: []) => void;
  vi.spyOn(branchApi, "list").mockImplementation(
    () =>
      new Promise((resolve) => {
        resolveBranches = resolve;
      }),
  );
  entitlements.loading = true;
  let mounts = 0;
  function Workspace() {
    useEffect(() => {
      mounts++;
    }, []);
    return <input aria-label="Draft" defaultValue="" />;
  }
  const render = () =>
    root!.render(
      <MemoryRouter initialEntries={[`/projects/${projects[0].id}/workspace`]}>
        <ProjectBranchProvider>
          <Workspace />
        </ProjectBranchProvider>
      </MemoryRouter>,
    );
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    render();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  expect(host.querySelector("input")).toBeNull();
  entitlements.loading = false;
  entitlements.canManage = true;
  await act(async () => {
    render();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  expect(host.querySelector("input")).toBeNull();
  await act(async () => {
    resolveBranches([]);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  const input = host.querySelector("input")!;
  input.value = "unsaved filter";
  await act(async () => {
    render();
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  expect(mounts).toBe(1);
  expect(host.querySelector("input")).toBe(input);
  expect(input.value).toBe("unsaved filter");
});

it("ends on the agent's last switch when a replay reports several at once", async () => {
  entitlements.canManage = true;
  const { branchApi } = await import("./api");
  const branch = {
    id: "00000000-0000-4000-8000-0000000000b1",
    project_id: projects[0].id,
    status: "active",
  } as Awaited<ReturnType<typeof branchApi.list>>[number];
  vi.spyOn(branchApi, "list").mockResolvedValue([branch]);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const settle = () =>
    act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
  await act(async () =>
    root!.render(
      <MemoryRouter initialEntries={[`/projects/${projects[0].id}/research`]}>
        <ProjectBranchProvider>
          <span>Chat</span>
        </ProjectBranchProvider>
      </MemoryRouter>,
    ),
  );
  await settle();
  const follow = (environmentId: string | null) =>
    window.dispatchEvent(
      new CustomEvent(AGENT_BRANCH_CHECKOUT_EVENT, {
        detail: { projectId: projects[0].id, environmentId, conversationId: "c" },
      }),
    );
  await act(async () => {
    follow(branch.id);
    follow(null);
  });
  await settle();
  expect(host.textContent).toBe("Chat");
  expect(getApiEnvironmentContext()?.environmentId).toBeNull();
  await act(async () => void follow(branch.id));
  await settle();
  expect(getApiEnvironmentContext()?.environmentId).toBe(branch.id);
});
