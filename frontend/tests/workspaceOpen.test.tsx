// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { listLinkedConversations } from "@/modules/workspace-hub/api";
import { useOpenAsset } from "@/modules/workspace/useOpenAsset";
import { WorkspaceStandalonePage } from "@/pages/WorkspaceStandalonePage";

vi.mock("@/modules/workspace-hub/api", () => ({ listLinkedConversations: vi.fn().mockResolvedValue([]) }));

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.clearAllMocks();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => { await act(async () => root.unmount()); host.remove(); });
function Actions() {
  const { openAsset, openAssetInfo } = useOpenAsset();
  const workspace = { kind: "network_workspace" as const, id: "w", project_id: "p" };
  return <>
    <button onClick={() => openAsset(workspace)}>Open workspace</button>
    <button onClick={() => openAssetInfo(workspace)}>Info</button>
    <button onClick={() => openAsset({ kind: "app_workspace", id: "a", project_id: "p" })}>Open app</button>
    <button onClick={() => openAsset({ kind: "file", id: "f", project_id: "p" })}>Open file</button>
  </>;
}
function Address() {
  const location = useLocation();
  return <output>{location.pathname + location.search + location.hash}</output>;
}
async function mount(path = "/projects/p/workspace") {
  await act(async () => root.render(<MemoryRouter initialEntries={[path]}>
    <Actions /><Address />
    <Routes>
      <Route path="/projects/:projectId/workspaces/:type/:workspaceId/standalone" element={<WorkspaceStandalonePage />} />
      <Route path="/projects/:projectId/transforms/:workspaceId/edit" element={<WorkspaceStandalonePage kind="transform" />} />
      <Route path="/projects/:projectId/document-workspaces/:workspaceId/edit" element={<WorkspaceStandalonePage kind="document_workspace" />} />
      <Route path="/projects/:projectId/publications/:publicationId/standalone" element={<WorkspaceStandalonePage kind="publication" />} />
      <Route path="*" element={null} />
    </Routes>
  </MemoryRouter>));
}
async function click(label: string) {
  await act(async () => [...host.querySelectorAll("button")].find((node) => node.textContent === label)!.click());
}
it("opens a workspace through the existing research tabs while Info and files keep normal routes", async () => {
  await mount();
  await click("Open workspace");
  expect(host.querySelector("output")!.textContent).toBe("/projects/p/research?workspace_kind=network&workspace_id=w");
  await click("Info");
  expect(host.querySelector("output")!.textContent).toBe("/projects/p/network/workspaces/w");
  await click("Open file");
  expect(host.querySelector("output")!.textContent).toBe("/projects/p/files/f");
});
it.each([
  ["workspaces/network/w/standalone", "network"],
  ["workspaces/spreadsheet/w/standalone", "spreadsheet"],
  ["workspaces/model_studio/w/standalone", "model_studio"],
  ["transforms/w/edit", "transform"],
  ["document-workspaces/w/edit", "document_workspace"],
  ["publications/w/standalone", "publication"],
])("redirects %s to workspace tabs and preserves focus locators", async (path, kind) => {
  await mount(`/projects/p/${path}?model=m&workspace_id=wrong#cell=A1`);
  expect(host.querySelector("output")!.textContent).toBe(`/projects/p/research?workspace_kind=${kind}&workspace_id=w&model=m#cell=A1`);
});
it("rejects an unknown workspace type without navigating", async () => {
  await mount("/projects/p/workspaces/unknown/w/standalone");
  expect(host.textContent).toContain("Unknown workspace.");
});

it("opens an app as a project tab without reading or resuming linked conversations", async () => {
  await mount();
  await click("Open app");
  expect(host.querySelector("output")!.textContent).toBe("/projects/p/research?workspace_kind=app&workspace_id=a");
  expect(listLinkedConversations).not.toHaveBeenCalled();
});

it("preserves query and locator when a legacy app link enters the workbench", async () => {
  await mount("/projects/p/workspaces/app/a/standalone?mode=review&workspace_kind=video&workspace_id=old#case");
  expect(host.querySelector("output")!.textContent).toBe("/projects/p/research?workspace_kind=app&workspace_id=a&mode=review#case");
});
