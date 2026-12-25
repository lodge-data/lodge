// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { setViewAs } from "@/api/viewAs";
import { ResearchConversationEntry } from "./ResearchConversationEntry";
import { createWorkspaceConversationOnce } from "./workspaceTabRequests";
vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
const { refresh } = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock("@/providers/ConversationsProvider", () => ({
  useConversations: () => ({ refresh }),
}));
vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({ activeProjectId: "project" }),
}));
vi.mock("./workspaceTabRequests", () => ({
  createWorkspaceConversationOnce: vi.fn(),
}));
let root: Root, host: HTMLDivElement;
function Harness() {
  const location = useLocation();
  return (
    <>
      <output>{location.search + location.hash}</output>
      <ResearchConversationEntry>
        <span>Workbench</span>
      </ResearchConversationEntry>
    </>
  );
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
});
async function mount(query = "") {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/project/research" + query]}>
        <Routes>
          <Route path="/projects/:projectId/research" element={<Harness />} />
        </Routes>
      </MemoryRouter>,
    ),
  );
}
it("resumes the latest chat regardless of starred ordering and lets it restore its own tabs", async () => {
  vi.mocked(apiFetch).mockResolvedValue([
    { id: "pinned-old", updated_at: "2026-01-01" },
    { id: "latest", updated_at: "2026-10-25" },
  ]);
  await mount();
  const params = new URLSearchParams(
    host.querySelector("output")!.textContent!,
  );
  expect(params.get("conversation")).toBe("latest");
  expect(params.has("page")).toBe(false);
  expect(host.textContent).toContain("Workbench");
  expect(createWorkspaceConversationOnce).not.toHaveBeenCalled();
  expect(refresh).not.toHaveBeenCalled();
  expect(apiFetch).toHaveBeenCalledWith(
    "/research/conversations?project_id=project",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});
it("preserves the requested workspace, panel choice, and citation when resuming", async () => {
  vi.mocked(apiFetch).mockResolvedValue([
    { id: "latest", updated_at: "2026-10-25" },
  ]);
  await mount(
    "?workspace_kind=ontology&workspace_id=studio&agent=closed#locator=source",
  );
  const output = host.querySelector("output")!.textContent!;
  expect(output).toContain("workspace_kind=ontology");
  expect(output).toContain("workspace_id=studio");
  expect(output).toContain("agent=closed");
  expect(output).toContain("conversation=latest");
  expect(output).toContain("#locator=source");
  expect(output).not.toContain("page=");
});
it.each(["?new=1", "?conversation=chosen"])(
  "honors an explicit chat choice: %s",
  async (query) => {
    await mount(query);
    expect(host.textContent).toContain("Workbench");
    expect(apiFetch).not.toHaveBeenCalled();
    expect(createWorkspaceConversationOnce).not.toHaveBeenCalled();
  },
);
it("creates a chat only when the project has none", async () => {
  vi.mocked(apiFetch).mockResolvedValue([]);
  vi.mocked(createWorkspaceConversationOnce).mockResolvedValue({
    id: "first",
    project_id: "project",
    title: null,
  });
  await mount("?page=%2Fprojects%2Fproject%2Fconnections");
  expect(host.querySelector("output")!.textContent).toContain(
    "conversation=first",
  );
  expect(host.querySelector("output")!.textContent).toContain("connections");
  expect(createWorkspaceConversationOnce).toHaveBeenCalledTimes(1);
  expect(refresh).toHaveBeenCalledTimes(1);
});
it("starts a newly created chat on the Library", async () => {
  vi.mocked(apiFetch).mockResolvedValue([]);
  vi.mocked(createWorkspaceConversationOnce).mockResolvedValue({
    id: "first",
    project_id: "project",
    title: null,
  });
  await mount();
  const params = new URLSearchParams(
    host.querySelector("output")!.textContent!,
  );
  expect(params.get("conversation")).toBe("first");
  expect(params.get("page")).toBe("/projects/project/workspace");
});
it("opens an unsaved chat while viewing as someone with none", async () => {
  vi.mocked(apiFetch).mockResolvedValue([]);
  setViewAs({
    token: "t",
    sessionId: "s1",
    projectId: "project",
    tenantId: null,
    label: "Theo Harlan",
    withheld: 0,
  });
  try {
    await mount();
  } finally {
    setViewAs(null);
  }
  const params = new URLSearchParams(
    host.querySelector("output")!.textContent!,
  );
  expect(params.get("new")).toBe("1");
  expect(params.get("conversation")).toBeNull();
  expect(params.get("page")).toBe("/projects/project/workspace");
  expect(createWorkspaceConversationOnce).not.toHaveBeenCalled();
});
it("does not create a replacement chat when the list fails, and offers retry", async () => {
  vi.mocked(apiFetch).mockRejectedValueOnce(new Error("Chat list unavailable"));
  await mount();
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(
    "Chat list unavailable",
  );
  expect(host.textContent).not.toContain("Workbench");
  expect(createWorkspaceConversationOnce).not.toHaveBeenCalled();
  vi.mocked(apiFetch).mockResolvedValue([
    { id: "latest", updated_at: "2026-10-25" },
  ]);
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toContain("Workbench");
});
