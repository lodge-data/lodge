// @vitest-environment jsdom
import { act, useLayoutEffect, useRef, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Harness } from "./WorkspaceTabSetTestHarness";

vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { tenant_id: "t", user_id: "u" } }),
}));
vi.mock("@/modules/branches/ProjectBranchContext", () => ({
  useProjectBranch: () => ({ activeEnvironment: null }),
}));
vi.mock("@/providers/ManifestProvider", () => ({
  ManifestProvider: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock("@/modules/workspace/useManifest", () => ({
  useWorkspaceManifest: () => ({ workspaces: [] }),
}));
vi.mock("@/components/layout/ShellSplitLayout", () => ({
  ShellTooltip: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock("@/modules/research-agent/WorkspaceFullscreen", () => ({
  WorkspaceFullscreen: ({
    children,
    chrome,
  }: {
    children: React.ReactNode;
    chrome: React.ReactNode;
  }) => (
    <>
      {chrome}
      {children}
    </>
  ),
}));
vi.mock("@/modules/research-agent/WorkspaceLauncher", () => ({
  WorkspaceLauncher: ({ onOpenLibrary }: { onOpenLibrary: () => void }) => (
    <button onClick={onOpenLibrary}>Open Library</button>
  ),
}));
vi.mock("@/modules/research-agent/standaloneWorkspaceRenderers", async () => ({
  WorkspaceRenderer: (await import("./WorkspaceTabSetTestPages")).EditorPage,
}));
vi.mock(
  "@/appRouteComponents",
  async () => import("./WorkspaceTabSetTestPages"),
);

function HomePage() {
  const { state } = useLocation();
  return <span>Normal Home page {JSON.stringify(state)}</span>;
}

let host: HTMLDivElement;
let root: Root;
beforeEach(async () => {
  await import("./AssetPageRouter");
  sessionStorage.clear();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});
async function mount(
  workspace = true,
  conversationId: string | null = "chat",
  query = "",
) {
  await act(async () =>
    root.render(
      <MemoryRouter
        key={query}
        initialEntries={["/projects/p/research" + query]}
      >
        <Routes>
          <Route
            path="/projects/:projectId/research"
            element={
              <Harness workspace={workspace} conversationId={conversationId} />
            }
          />
          <Route
            path="/projects/:projectId/home"
            element={<HomePage />}
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
}
async function click(label: string) {
  const target = [
    ...host.querySelectorAll<HTMLElement>("[role=tab],button,a"),
  ].find(
    (n) =>
      n.textContent === label &&
      !n.closest("[hidden]") &&
      !n.closest('[aria-hidden="true"]'),
  );
  expect(target, label).toBeDefined();
  await act(async () =>
    target!.dispatchEvent(
      new MouseEvent("click", { bubbles: true, cancelable: true }),
    ),
  );
}
async function fill(label: string, value: string) {
  const input = host.querySelector<HTMLInputElement>(
    `[aria-label="${label}"]`,
  )!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
it("keeps Library, info, related assets, and workspaces as peer tabs without replacing the chat route", async () => {
  await mount();
  await fill("Editor draft", "unsaved SQL");
  await click("Library");
  await fill("Library filter", "report");
  await click("Asset info");
  await click("Related file");
  expect(
    [...host.querySelectorAll("[role=tab]")].map((n) =>
      n.getAttribute("aria-label"),
    ),
  ).toEqual(
    expect.arrayContaining(["SQL", "Library", "Info first", "Info second"]),
  );
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/research",
  );
  await click("SQL");
  expect(
    host.querySelector<HTMLInputElement>('[aria-label="Editor draft"]')!.value,
  ).toBe("unsaved SQL");
  await click("Library");
  expect(
    host.querySelector<HTMLInputElement>('[aria-label="Library filter"]')!
      .value,
  ).toBe("report");
  await click("Asset info");
  expect(
    host.querySelectorAll('[aria-label="Info first"][role=tab]'),
  ).toHaveLength(1);
});
it("opens Library with no workspace and opens a workspace in the same tabset", async () => {
  await mount(false);
  expect(
    host.querySelector("[role=tab][aria-selected=true]")!.textContent,
  ).toContain("Library");
  await click("Open SQL");
  expect(
    host.querySelector("[role=tab][aria-selected=true]")!.textContent,
  ).toContain("SQL");
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/research",
  );
});
it("lets ordinary project navigation leave the tabset", async () => {
  await mount(false);
  await click("Home");
  expect(host.textContent).toContain("Normal Home page");
  expect(host.querySelector("[role=tablist]")).toBeNull();
});
it("carries a tab page's history state when it navigates out of the tabset", async () => {
  await mount(false);
  await click("Home with state");
  expect(host.textContent).toContain('Normal Home page {"from":"library"}');
});
it("keeps a visible page after closing the last workspace", async () => {
  await mount();
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>('[aria-label="Close SQL tab"]')!
      .click(),
  );
  expect(
    host.querySelector("[role=tab][aria-selected=true]")!.textContent,
  ).toContain("Library");
});
it("keeps a remaining info page selected when Library and another info page close", async () => {
  await mount(false);
  await click("Asset info");
  await click("Related file");
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>('[aria-label="Close Library tab"]')!
      .click(),
  );
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>('[aria-label="Close Info second tab"]')!
      .click(),
  );
  expect(
    host.querySelector("[role=tab][aria-selected=true]")!.textContent,
  ).toContain("Info first");
});

it("does not persist Library tabs before a conversation exists", async () => {
  await mount(false, null);
  expect(
    host.querySelector("[role=tab][aria-selected=true]")!.textContent,
  ).toContain("Library");
  expect(
    Object.keys(sessionStorage).filter((key) =>
      key.startsWith("lodge.asset-tabs."),
    ),
  ).toEqual([]);
});

it("opens portalled source links as peer tabs and reuses an existing asset tab", async () => {
  await mount();
  await fill("Editor draft", "unsaved SQL");
  const link = document.createElement("a");
  link.setAttribute("data-lodge-source-link", "");
  link.href = "/projects/p/files/source";
  link.target = "_blank";
  document.body.append(link);
  try {
    for (let index = 0; index < 2; index++) {
      const event = new MouseEvent("click", {
        bubbles: true,
        cancelable: true,
      });
      await act(async () => {
        link.dispatchEvent(event);
      });
      expect(event.defaultPrevented).toBe(true);
    }
    expect(
      host.querySelectorAll('[role=tab][aria-label="Info source"]'),
    ).toHaveLength(1);
    expect(
      host.querySelector("[role=tab][aria-selected=true]")?.textContent,
    ).toContain("Info source");
    expect(host.querySelector("output")?.textContent).toBe(
      "/projects/p/research",
    );
    await click("SQL");
    expect(
      host.querySelector<HTMLInputElement>('[aria-label="Editor draft"]')
        ?.value,
    ).toBe("unsaved SQL");
    await click("Info source");
    link.href =
      "/projects/p/research?workspace_kind=transform&workspace_id=sql#locator=example";
    await act(async () => {
      link.click();
    });
    expect(
      host.querySelector("[role=tab][aria-selected=true]")?.textContent,
    ).toContain("SQL");
    expect(
      host.querySelectorAll('[role=tab][aria-label="Info source"]'),
    ).toHaveLength(1);
  } finally {
    link.remove();
  }
});

it("leaves modified, foreign-project, external and unsupported source links to the browser", async () => {
  await mount();
  const link = document.createElement("a");
  link.setAttribute("data-lodge-source-link", "");
  document.body.append(link);
  // Stop the browser navigation only after checking whether the tabset accepted it.
  let accepted = false;
  const inspect = (event: MouseEvent) => {
    accepted = event.defaultPrevented;
    event.preventDefault();
  };
  link.addEventListener("click", inspect);
  try {
    for (const [href, modifiers] of [
      ["/projects/p/files/source", { ctrlKey: true }],
      ["/projects/p/files/source", { metaKey: true }],
      ["/projects/p/files/source", { shiftKey: true }],
      ["/projects/p/files/source", { altKey: true }],
      ["/projects/another/files/source", {}],
      ["https://example.com/projects/p/files/source", {}],
      ["/projects/p/home", {}],
    ] as const) {
      link.href = href;
      await act(async () => {
        link.dispatchEvent(
          new MouseEvent("click", {
            bubbles: true,
            cancelable: true,
            ...modifiers,
          }),
        );
      });
      expect(accepted, href).toBe(false);
    }
  } finally {
    link.remove();
  }
});

it("keeps Library chrome while an explicit workspace is opening without showing the launcher", async () => {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p/research"]}>
        <Harness workspace={false} openingWorkspace />
      </MemoryRouter>,
    ),
  );
  expect(host.querySelector('[role="status"]')?.textContent).toBe(
    "Opening workspace…",
  );
  expect(
    [...host.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent),
  ).toEqual(["Library"]);
  expect(host.querySelector('[aria-label="Library filter"]')).toBeNull();
});

it("preserves an existing editor while another workspace is opening", async () => {
  const render = (openingWorkspace: boolean) => (
    <MemoryRouter initialEntries={["/projects/p/research"]}>
      <Harness workspace openingWorkspace={openingWorkspace} />
    </MemoryRouter>
  );
  await act(async () => root.render(render(false)));
  const editor = host.querySelector('[aria-label="Editor draft"]');
  expect(editor).not.toBeNull();
  await act(async () => root.render(render(true)));
  expect(host.querySelector('[aria-label="Editor draft"]')).toBe(editor);
  expect(host.querySelector('[role="status"]')?.textContent).toBe(
    "Opening workspace…",
  );
});

it("replaces a table redirect in the same tab slot without reordering the other tabs", async () => {
  await mount(true);
  await click("Library");
  const open = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Open table",
  )!;
  await act(async () => open.click());
  expect(
    [...host.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent),
  ).toEqual(["Library", "SQL", "Data table"]);
  const resolve = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Resolve spreadsheet",
  )!;
  await act(async () => resolve.click());
  expect(
    [...host.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent),
  ).toEqual(["Library", "SQL", "sheet"]);
});

it("gives a redirect's tab slot to the page it lands on", async () => {
  await mount(true);
  await click("Library");
  await click("Open table");
  await click("Library");
  await click("Asset info");
  const tabs = () =>
    [...host.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent);
  expect(tabs()).toEqual(["Library", "SQL", "Data table", "Info first"]);
  await click("Data table");
  await click("Show table page");
  expect(tabs()).toEqual(["Library", "SQL", "Info table", "Info first"]);
  expect(
    host.querySelector('[role="tab"][aria-selected="true"]')?.textContent,
  ).toBe("Info table");
});

it("opens a record from workspace content as a peer tab and retains the workspace", async () => {
  await mount();
  await fill("Editor draft", "unsaved SQL");
  await click("Open record");
  await click("Related file");
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/research",
  );
  expect(
    [...host.querySelectorAll("[role=tab]")].map((n) =>
      n.getAttribute("aria-label"),
    ),
  ).toEqual(
    expect.arrayContaining(["SQL", "Library", "Info record", "Info second"]),
  );
  await click("SQL");
  expect(
    host.querySelector<HTMLInputElement>('[aria-label="Editor draft"]')!.value,
  ).toBe("unsaved SQL");
  await click("Open record");
  expect(
    host.querySelectorAll('[role=tab][aria-label="Info record"]'),
  ).toHaveLength(1);
});

it("opens project sidebar destinations in the existing tabset and retains their state", async () => {
  await mount();
  await fill("Editor draft", "unsaved SQL");
  await click("Connections shortcut");
  await fill("connections draft", "account setting");
  expect(host.querySelector("output")!.textContent).toBe(
    "/projects/p/research",
  );
  await click("SQL");
  expect(
    host.querySelector<HTMLInputElement>('[aria-label="Editor draft"]')!.value,
  ).toBe("unsaved SQL");
  await click("Connections shortcut");
  expect(
    host.querySelector<HTMLInputElement>('[aria-label="connections draft"]')!
      .value,
  ).toBe("account setting");
  expect(
    host.querySelectorAll('[role=tab][aria-label="connections"]'),
  ).toHaveLength(1);
});

it("focuses an already-open workspace from a sidebar shortcut while Library is selected", async () => {
  await mount();
  await fill("Editor draft", "unsaved SQL");
  await click("Library");
  await click("Workspace shortcut");
  expect(
    host
      .querySelector('[role="tab"][aria-selected="true"]')
      ?.getAttribute("aria-label"),
  ).toBe("SQL");
  expect(
    host.querySelector<HTMLInputElement>('[aria-label="Editor draft"]')!.value,
  ).toBe("unsaved SQL");
  expect(host.querySelectorAll('[role="tab"][aria-label="SQL"]')).toHaveLength(
    1,
  );
});

it("consumes a sidebar page request while retaining the conversation and panel choice", async () => {
  await mount(
    true,
    "chat",
    "?conversation=chat&agent=closed&page=%2Fprojects%2Fp%2Fconnections",
  );
  const query = new URLSearchParams(
    host.querySelector('[aria-label="Current query"]')!.textContent!,
  );
  expect(query.get("conversation")).toBe("chat");
  expect(query.get("agent")).toBe("closed");
  expect(query.has("page")).toBe(false);
  expect(
    host
      .querySelector('[role="tab"][aria-selected="true"]')
      ?.getAttribute("aria-label"),
  ).toBe("connections");
});
it("ignores invalid sidebar destinations without opening or consuming them", async () => {
  for (const page of [
    "http://[",
    "/projects/other/connections",
    "https://example.com/projects/p/connections",
  ]) {
    await mount(
      true,
      "chat",
      "?conversation=chat&page=" + encodeURIComponent(page),
    );
    const query = new URLSearchParams(
      host.querySelector('[aria-label="Current query"]')!.textContent!,
    );
    expect(query.get("page")).toBe(page);
    expect(
      host.querySelector('[role="tab"][aria-label="connections"]'),
    ).toBeNull();
  }
});

it("retains a project page request until its conversation has hydrated", async () => {
  const query = "?conversation=chat&page=%2Fprojects%2Fp%2Fconnections";
  await mount(true, null, query);
  expect(
    host.querySelector('[aria-label="Current query"]')!.textContent,
  ).toContain("page=");
  expect(
    host.querySelector('[role="tab"][aria-label="connections"]'),
  ).toBeNull();
  await mount(true, "chat", query);
  expect(
    host
      .querySelector('[role="tab"][aria-selected="true"]')
      ?.getAttribute("aria-label"),
  ).toBe("connections");
  expect(
    host.querySelector('[aria-label="Current query"]')!.textContent,
  ).not.toContain("page=");
});

it("moves a record tab to its branch copy in place", async () => {
  await mount();
  await click("Open record");
  await click("Library");
  await click("Asset info");
  const tabs = () =>
    [...host.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent);
  expect(tabs()).toEqual(["Library", "SQL", "Info record", "Info first"]);
  await click("Info record");
  await click("Follow branch copy");
  expect(tabs()).toEqual(["Library", "SQL", "Info record-copy", "Info first"]);
  expect(
    host.querySelector('[role="tab"][aria-selected="true"]')?.textContent,
  ).toBe("Info record-copy");
  const stored = JSON.parse(
    sessionStorage.getItem("lodge.asset-tabs.t.u.p.main.chat") ?? "[]",
  ) as { href: string }[];
  expect(stored.map((page) => page.href)).toEqual([
    "/projects/p/workspace",
    "/projects/p/entities/record-copy",
    "/projects/p/files/first",
  ]);
});

async function refresh(query = "") {
  await act(async () => root.unmount());
  root = createRoot(host);
  await mount(true, "chat", query);
}
const selectedTab = () =>
  host.querySelector("[role=tab][aria-selected=true]")?.textContent ?? "";

it("restores Library on refresh when it was selected over the server's active workspace", async () => {
  await mount();
  expect(selectedTab()).toContain("SQL");
  await click("Library");
  await refresh();
  expect(selectedTab()).toContain("Library");
});
it("restores the workspace tab on refresh when it was selected after Library", async () => {
  await mount();
  await click("Library");
  await click("SQL");
  await refresh();
  expect(selectedTab()).toContain("SQL");
});
/** Reads the DOM in its own layout effect: after the tab set's first commit,
 *  before any passive effect could correct the selection. */
function FirstCommit({
  children,
  onCommit,
}: {
  children: ReactNode;
  onCommit: (selected: string | null) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    onCommit(
      ref.current
        ?.querySelector("[role=tab][aria-selected=true]")
        ?.getAttribute("aria-label") ?? null,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return <div ref={ref}>{children}</div>;
}
it("paints a requested page as the selected tab in the first commit", async () => {
  let selected: string | null | undefined;
  await act(async () =>
    root.render(
      <MemoryRouter
        initialEntries={[
          "/projects/p/research?conversation=chat&page=%2Fprojects%2Fp%2Fconnections",
        ]}
      >
        <Routes>
          <Route
            path="/projects/:projectId/research"
            element={
              <FirstCommit onCommit={(value) => (selected = value)}>
                <Harness workspace conversationId="chat" />
              </FirstCommit>
            }
          />
        </Routes>
      </MemoryRouter>,
    ),
  );
  expect(selected).toMatch(/^connections$/i);
});

it("opens independent Library tabs and restores each folder after switching and reload", async () => {
  await mount();
  await click("Library");
  await click("Folder one");
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>(
        '[aria-label="Open a new workspace tab"]',
      )!
      .click(),
  );
  await click("Open Library");
  await click("Folder two");
  const libraries = () => [
    ...host.querySelectorAll<HTMLElement>('[role="tab"][aria-label="Library"]'),
  ];
  expect(libraries()).toHaveLength(2);
  const activeLocation = () =>
    host.querySelector<HTMLElement>(
      '[role="tabpanel"]:not([hidden]) [aria-label="Library location"]',
    )?.textContent;
  expect(activeLocation()).toBe("?folder=two");
  await act(async () => libraries()[0].click());
  expect(activeLocation()).toBe("?folder=one");
  await act(async () => libraries()[1].click());
  expect(activeLocation()).toBe("?folder=two");
  await refresh();
  expect(libraries()).toHaveLength(2);
  expect(activeLocation()).toBe("?folder=two");
  await act(async () => libraries()[0].click());
  expect(activeLocation()).toBe("?folder=one");
});
