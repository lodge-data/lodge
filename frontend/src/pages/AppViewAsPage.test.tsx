// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppViewAsPage } from "./AppViewAsPage";

const api = vi.hoisted(() => ({
  startReady: vi.fn(),
  enterSession: vi.fn(),
  listSessions: vi.fn(),
  accessRequest: vi.fn(),
}));
vi.mock("@/modules/viewAs/api", async (original) => ({
  ...(await original<typeof import("@/modules/viewAs/api")>()),
  startReady: api.startReady,
  enterSession: api.enterSession,
  listSessions: api.listSessions,
}));
vi.mock("@/modules/admin/dataAccess/api", async (original) => ({
  ...(await original<typeof import("@/modules/admin/dataAccess/api")>()),
  accessRequest: api.accessRequest,
}));
vi.mock("@/hooks/useIsSystemAdmin", () => ({ useIsSystemAdmin: () => false }));
vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({ projects: [], projectsLoaded: true }),
}));
vi.mock("@/components/layout/FullScreenLoader", () => ({
  FullScreenLoader: () => <p>Opening</p>,
}));

const ANA = { id: "ana", name: "Ana Diaz", email: "ana@example.com" };
const ANASTASIA = { id: "nas", name: "Anastasia Wu", email: "wu@example.com" };

let root: Root;
let host: HTMLElement;
async function openLink(query: string) {
  host = document.createElement("div");
  root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[`/projects/p1/apps/a1/view-as?${query}`]}>
        <Routes>
          <Route
            path="/projects/:projectId/apps/:workspaceId/view-as"
            element={<AppViewAsPage />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}
const people = (...found: unknown[]) =>
  api.accessRequest.mockResolvedValue({ people: found });
const listed = (guests: unknown[] = [], apps: unknown[] = []) =>
  api.listSessions.mockResolvedValue({ sessions: [], guests, apps });

describe("a link that opens an app as someone", () => {
  beforeEach(() => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.clearAllMocks();
    listed();
    api.startReady.mockResolvedValue({ started: { id: "s" }, ready: {} });
  });
  afterEach(() => {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  });

  it("opens the branch as the one person named", async () => {
    people(ANA);
    await openLink("as=Ana&branch=b1");
    expect(api.startReady).toHaveBeenCalledOnce();
    expect(api.startReady.mock.calls[0][1].subject).toMatchObject({
      kind: "user",
      subject_id: "ana",
      publication_id: null,
    });
    expect(api.enterSession.mock.calls[0][3]).toBe(
      "/projects/p1/apps/a1/run?branch=b1",
    );
  });

  it("asks which person when several match, and starts nothing before", async () => {
    people(ANA, ANASTASIA);
    await openLink("as=Ana&branch=b1");
    expect(api.startReady).not.toHaveBeenCalled();
    const choice = [...host.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("Anastasia"),
    )!;
    await act(async () => choice.click());
    expect(api.startReady.mock.calls[0][1].subject.subject_id).toBe("nas");
  });

  it("prefers an exact name over a longer one", async () => {
    people(ANA, { ...ANASTASIA, name: "Ana Diaz-Wu" });
    await openLink("as=ana%20diaz");
    expect(api.startReady.mock.calls[0][1].subject.subject_id).toBe("ana");
    expect(api.enterSession.mock.calls[0][3]).toBe(
      "/projects/p1/apps/a1/run?branch=main",
    );
  });

  it("says a guest does not see the test version instead of showing Main", async () => {
    people();
    listed(
      [{ id: "g1", name: "Cy Lane", status: "active", records: ["Cy Lane"] }],
      [{ id: "pub", name: "Ops", workspace_id: "a1" }],
    );
    await openLink("as=Cy&branch=b1");
    expect(api.startReady).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Cy Lane is a guest");
  });

  it("shows why the server refused", async () => {
    api.accessRequest.mockRejectedValue(new Error("Not allowed"));
    await openLink("as=Ana");
    expect(host.querySelector('[role="alert"]')?.textContent).toBe(
      "Not allowed",
    );
    expect(api.enterSession).not.toHaveBeenCalled();
  });

  it("offers everyone when nobody matches, and opens nobody by itself", async () => {
    api.accessRequest.mockImplementation((_context: unknown, path: string) =>
      Promise.resolve({ people: path.includes("q=") ? [] : [ANA] }),
    );
    await openLink("as=Zed");
    expect(host.textContent).toContain("Nobody here is called “Zed”.");
    expect(host.textContent).toContain("Ana Diaz");
    expect(api.startReady).not.toHaveBeenCalled();
  });

  it("says when there is nobody at all", async () => {
    people();
    await openLink("as=Zed");
    expect(host.textContent).toContain("Nobody here matches “Zed”.");
  });
});
