// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import {
  Link,
  MemoryRouter,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProjectHomePage } from "./ProjectHomePage";
import { fetchProjectWorkspace } from "@/modules/workspace/api";
import { HomeSetupGate } from "@/modules/setup/HomeSetupGate";
import { listLinkedConversations } from "@/modules/workspace-hub/api";

vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({
    activeProjectId: "p",
    activeProject: { name: "Project" },
  }),
}));
vi.mock("@/hooks/useProjectActiveWork", () => ({
  useProjectActiveWork: () => [],
}));
// The hidden-records card reads the signed-in person's access settings; its
// own tests cover it.
vi.mock("@/modules/admin/dataAccess/HiddenRecordsCard", () => ({
  HiddenRecordsCard: () => null,
}));
vi.mock("@/modules/setup/HomeSetupGate", () => ({
  HomeSetupGate: vi.fn(() => null),
}));
vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(async (path: string) =>
    path.includes("/activity/") ? { entries: [] } : [],
  ),
}));
vi.mock("@/modules/workspace/api", () => ({ fetchProjectWorkspace: vi.fn() }));
vi.mock("@/modules/workspace-hub/api", () => ({
  listLinkedConversations: vi.fn(),
}));
let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.clearAllMocks();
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
  const l = useLocation();
  return <output>{l.pathname + l.search}</output>;
}
async function mount(kind = "app_workspace") {
  vi.mocked(fetchProjectWorkspace).mockResolvedValue({
    assets: [
      {
        id: "workspace",
        project_id: "p",
        name: "Selected workspace",
        kind,
        updated_at: "2026-01-01T00:00:00Z",
      },
    ],
  } as never);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p/home"]}>
        <Address />
        <Routes>
          <Route
            path="/projects/:projectId/home"
            element={<ProjectHomePage />}
          />
          <Route path="*" element={null} />
        </Routes>
      </MemoryRouter>,
    ),
  );
}
async function open(which: "resume" | "asset") {
  const links = [...host.querySelectorAll("a")].filter((a) =>
    a.textContent?.includes("Selected workspace"),
  );
  const link = links.find((a) =>
    which === "resume"
      ? a.textContent?.includes("Resume")
      : !a.textContent?.includes("Resume"),
  )!;
  expect(link).toBeDefined();
  await act(async () =>
    link.dispatchEvent(
      new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }),
    ),
  );
}
it.each(["resume", "asset"] as const)(
  "opens the selected app from the %s link without requiring chat access",
  async (which) => {
    vi.mocked(listLinkedConversations).mockResolvedValue([
      { id: "existing-chat", updated_at: "2026-01-02" },
    ] as never);
    await mount();
    await open(which);
    const url = new URL(
      host.querySelector("output")!.textContent!,
      "https://lodge.test",
    );
    expect(url.pathname).toBe("/projects/p/research");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      workspace_kind: "app",
      workspace_id: "workspace",
    });
    expect(listLinkedConversations).not.toHaveBeenCalled();
  },
);
it("keeps the workspace target for an ordinary workspace tile", async () => {
  vi.mocked(listLinkedConversations).mockResolvedValue([
    { id: "chat", updated_at: "2026-01-02" },
  ] as never);
  await mount("network_workspace");
  await open("asset");
  expect(host.querySelector("output")!.textContent).toContain(
    "workspace_kind=network&workspace_id=workspace&conversation=chat",
  );
});
it("opens the requested workspace when the linked-chat lookup fails", async () => {
  vi.mocked(listLinkedConversations).mockRejectedValue(new Error("offline"));
  await mount();
  await open("asset");
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/research?workspace_kind=app&workspace_id=workspace",
  );
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

async function renderHome() {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p/home"]}>
        <Address />
        <Link to="/projects/other/home">Switch project</Link>
        <Routes>
          <Route
            path="/projects/:projectId/home"
            element={<ProjectHomePage />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}

it("shows loading, preserves a failed request as an error, and retries into real assets", async () => {
  const request = deferred<never>();
  vi.mocked(fetchProjectWorkspace).mockReturnValueOnce(request.promise);
  await renderHome();
  expect(host.querySelector('[aria-label="Loading apps"]')).not.toBeNull();
  expect(host.textContent).toContain("Loading workspaces…");
  expect(host.textContent).not.toContain("No apps yet");
  await act(async () => request.reject(new Error("Gateway Time-out")));
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(
    "Could not load apps and workspaces.",
  );
  expect(host.textContent).not.toContain("No apps yet");
  expect(host.textContent).not.toContain("Nothing here yet.");
  expect(vi.mocked(HomeSetupGate).mock.lastCall?.[0].assets).toBeNull();

  const retry = deferred<never>();
  vi.mocked(fetchProjectWorkspace).mockReturnValueOnce(retry.promise);
  const button = [...host.querySelectorAll("button")].find(
    (node) => node.textContent === "Retry",
  )!;
  await act(async () => button.click());
  expect(host.querySelector('[role="alert"]')).toBeNull();
  expect(host.textContent).toContain("Loading workspaces…");
  expect(fetchProjectWorkspace).toHaveBeenCalledTimes(2);
  await act(async () =>
    retry.resolve({
      assets: [
        {
          id: "app",
          kind: "app_workspace",
          name: "Operations app",
          updated_at: "2026-01-01",
        },
        {
          id: "network",
          kind: "network_workspace",
          name: "Operations map",
          updated_at: "2026-01-01",
        },
      ],
    } as never),
  );
  expect(host.textContent).toContain("Operations app");
  expect(host.textContent).toContain("Operations map");
  expect(host.textContent).not.toContain("Loading workspaces…");
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it("shows empty-project guidance only after a successful empty response", async () => {
  vi.mocked(fetchProjectWorkspace).mockResolvedValue({ assets: [] } as never);
  await renderHome();
  expect(host.textContent).toContain("No apps yet");
  expect(host.textContent).toContain("Nothing here yet.");
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it("ignores late results after switching projects", async () => {
  const previous = deferred<never>();
  const current = deferred<never>();
  vi.mocked(fetchProjectWorkspace)
    .mockReturnValueOnce(previous.promise)
    .mockReturnValueOnce(current.promise);
  await renderHome();
  const oldSignal = vi.mocked(fetchProjectWorkspace).mock.calls[0][1]!.signal!;
  const switchLink = [...host.querySelectorAll("a")].find(
    (node) => node.textContent === "Switch project",
  )!;
  await act(async () =>
    switchLink.dispatchEvent(
      new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }),
    ),
  );
  expect(oldSignal.aborted).toBe(true);
  await act(async () =>
    previous.resolve({
      assets: [{ id: "old", kind: "app_workspace", name: "Old project app" }],
    } as never),
  );
  expect(host.textContent).not.toContain("Old project app");
  expect(host.textContent).toContain("Loading workspaces…");
  await act(async () =>
    current.resolve({
      assets: [
        {
          id: "new",
          kind: "app_workspace",
          name: "New project app",
          updated_at: "2026-01-01",
        },
      ],
    } as never),
  );
  expect(host.textContent).toContain("New project app");
});

it("does not show the previous project's cards while the next project loads", async () => {
  vi.mocked(fetchProjectWorkspace).mockResolvedValueOnce({
    assets: [
      {
        id: "old",
        kind: "app_workspace",
        name: "Previous project app",
        updated_at: "2026-01-01",
      },
    ],
  } as never);
  await renderHome();
  expect(host.textContent).toContain("Previous project app");
  const next = deferred<never>();
  vi.mocked(fetchProjectWorkspace).mockReturnValueOnce(next.promise);
  const switchLink = [...host.querySelectorAll("a")].find(
    (node) => node.textContent === "Switch project",
  )!;
  await act(async () =>
    switchLink.dispatchEvent(
      new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }),
    ),
  );
  expect(host.textContent).not.toContain("Previous project app");
  expect(host.textContent).toContain("Loading workspaces…");
  await act(async () => next.reject(new Error("offline")));
  expect(host.querySelector('[role="alert"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Previous project app");
});
