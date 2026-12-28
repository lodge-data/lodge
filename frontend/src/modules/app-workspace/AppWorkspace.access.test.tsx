// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AppWorkspace } from "./AppWorkspace";

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  fetchFull: vi.fn(),
  can: { value: false },
  run: vi.fn(),
  runLatest: vi.fn(),
  invalidate: vi.fn(),
}));
vi.mock("./api", () => ({
  fetchAppWorkspaceSource: mocks.fetch, fetchAppWorkspace: mocks.fetchFull,
  createAppIdeSession: vi.fn(), closeAppIdeSession: vi.fn(),
  fetchAppIdeSessionStatus: vi.fn(), saveAppIdeSession: vi.fn(),
}));
vi.mock("@/providers/ThemeProvider", () => ({ useTheme: () => ({ resolved: "light", tone: "neutral" }) }));
vi.mock("@/hooks/useProjectEntitlements", () => ({ useProjectEntitlements: () => ({ has: () => mocks.can.value }) }));
vi.mock("./useAppWorkspacePreviewBuild", () => ({
  useAppWorkspacePreviewBuild: () => ({
    build: { status: "idle" }, runId: 0, runRevision: null, previewErrors: [],
    previewStatus: "not_run", runtimeContext: {}, invalidateBuild: mocks.invalidate,
    runLoadedWorkspace: mocks.run,
    runLatestRevision: mocks.runLatest,
  }),
}));
vi.mock("./useAppWorkspaceAgentBridge", () => ({ useAppWorkspaceAgentBridge: () => {} }));
vi.mock("./AppWorkspaceWorkbench", () => ({
  AppWorkspaceWorkbench: ({ workspace, canEdit, onRun }: { workspace: { name: string; writeback_review?: { scope: string } | null }; canEdit: boolean; onRun: () => void }) =>
    <><output>{workspace.name}{canEdit ? " editor" : " viewer"}{workspace.writeback_review?.scope}</output><button onClick={onRun}>Rerun</button></>,
}));

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.createElement("div");
const root = createRoot(host);
const workspace = { id: "app", revision: 1, project_id: "project", name: "Review app" };
beforeEach(() => { vi.clearAllMocks(); mocks.can.value = false; mocks.fetchFull.mockResolvedValue({ ...workspace, writeback_review: { scope: " reviewed" } }); mocks.fetch.mockResolvedValue(workspace); });
afterEach(async () => { await act(async () => root.render(null)); });

async function mount(projectId = "project") {
  await act(async () => root.render(
    <AppWorkspace initialData={{ workspace_id: "app" }} expectedProjectId={projectId} />,
  ));
}

it("runs the native preview without an agent provider or editing entitlements", async () => {
  await mount();
  expect(host.textContent).toContain("Review app viewer");
  expect(mocks.run).toHaveBeenCalledWith(workspace);
});

it("reloads the latest saved source when rerunning the preview", async () => {
  await mount();
  await act(async () => host.querySelector("button")!.click());
  expect(mocks.runLatest).toHaveBeenCalledWith();
});

it("does not compile an app returned for a different project", async () => {
  await mount("other-project");
  expect(host.textContent).toContain("App not found in this project.");
  expect(mocks.run).not.toHaveBeenCalled();
});

it("retains server authorization failures without building a preview", async () => {
  mocks.fetch.mockRejectedValue(new Error("App not found"));
  await mount();
  expect(host.textContent).toContain("App not found");
  expect(mocks.run).not.toHaveBeenCalled();
});

it("runs the app without asking for the review of its edits", async () => {
  await mount();
  expect(mocks.run).toHaveBeenCalledWith(workspace);
  expect(mocks.fetchFull).not.toHaveBeenCalled();
});

it("runs an editor's app before its review arrives", async () => {
  mocks.can.value = true;
  let arrive: (value: unknown) => void = () => {};
  mocks.fetchFull.mockReturnValue(new Promise((resolve) => { arrive = resolve; }));
  await mount();
  expect(mocks.run).toHaveBeenCalledWith(workspace);
  expect(host.textContent).toContain("Review app editor");
  await act(async () => arrive({ ...workspace, writeback_review: { scope: " reviewed" } }));
  expect(host.textContent).toContain("reviewed");
});
