// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AccessContext } from "@/modules/admin/dataAccess/api";
import { emptySubject, type Subject } from "./api";
import { useViewAsLauncher } from "./useViewAsLauncher";

const api = vi.hoisted(() => ({
  startReady: vi.fn(),
  enterSession: vi.fn(),
  viewStateOf: vi.fn(() => ({
    token: "secret",
    sessionId: "session-1",
    projectId: "project-1",
    tenantId: null,
    label: "Lena",
    withheld: [],
  })),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  startReady: api.startReady,
  enterSession: api.enterSession,
  viewStateOf: api.viewStateOf,
}));

const context = { projectId: "project-1", tenantId: null } as AccessContext;
const guest: Subject = {
  ...emptySubject("guest"),
  subject_id: "guest-1",
  publication_id: "app-1",
};

const opening = { app: "Acme Internal Ops", person: "Will Abbott" };

/** A tab the launcher can write into, as it can into a same-origin about:blank. */
function fakeTab() {
  const doc = document.implementation.createHTMLDocument("");
  return {
    opener: window as Window | null,
    closed: false,
    document: doc,
    location: { href: "" },
    close: vi.fn(),
  };
}

let launcher: ReturnType<typeof useViewAsLauncher>;
function Harness() {
  launcher = useViewAsLauncher(context);
  return null;
}

let container: HTMLDivElement;
let root: Root;

function readyAs(publicationId: string | null, appPath: string | null) {
  api.startReady.mockResolvedValue({
    started: {
      id: "session-1",
      token: "secret",
      subject: { publication_id: publicationId },
    },
    ready: { status: "ready", app_path: appPath },
  });
}

beforeEach(async () => {
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root.render(<Harness />));
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.restoreAllMocks();
  api.startReady.mockReset();
  api.enterSession.mockReset();
});

describe("useViewAsLauncher", () => {
  it("opens the app's tab at the click and sends it to the app once ready", async () => {
    const tab = fakeTab();
    const open = vi
      .spyOn(window, "open")
      .mockReturnValue(tab as unknown as Window);
    readyAs("app-1", "/a/token");
    let opened = 0;
    let shown = "";
    api.startReady.mockImplementation(async () => {
      // The tab is opened before the wait, while the click still counts,
      // and says what is opening instead of staying blank.
      opened = open.mock.calls.length;
      shown = tab.document.body.textContent ?? "";
      return {
        started: {
          id: "session-1",
          token: "secret",
          subject: { publication_id: "app-1" },
        },
        ready: { status: "ready", app_path: "/a/token" },
      };
    });

    await act(() => launcher.launch({ subject: guest }, opening));

    expect(opened).toBe(1);
    expect(shown).toContain("Opening Acme Internal Ops as Will Abbott");
    expect(tab.document.title).toContain("Will Abbott");
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith("about:blank", "_blank");
    expect(tab.opener).toBeNull();
    expect(tab.location.href).toMatch(
      /^\/a\/token#view-as=secret&session=session-1/,
    );
    expect(tab.close).not.toHaveBeenCalled();
    expect(launcher.error).toBe("");
  });

  it("says the browser blocked the tab instead of opening one later", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    readyAs("app-1", "/a/token");

    await act(() => launcher.launch({ persona_id: "persona-1" }, opening));

    expect(open).toHaveBeenCalledTimes(1);
    expect(launcher.error).toMatch(/blocked the app's tab/);
  });

  it("says in the opened tab why the view cannot start", async () => {
    const tab = fakeTab();
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    api.startReady.mockRejectedValue(
      new Error("That guest does not belong here."),
    );

    await act(() => launcher.launch({ subject: guest }, opening));

    const alert = tab.document.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain(
      "Could not open Acme Internal Ops as Will Abbott",
    );
    expect(alert?.textContent).toContain("That guest does not belong here.");
    expect(tab.close).not.toHaveBeenCalled();
    expect(tab.location.href).toBe("");
    expect(launcher.error).toBe("That guest does not belong here.");
  });

  it("says in the opened tab when the app is no longer published", async () => {
    const tab = fakeTab();
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    readyAs("app-1", null);

    await act(() => launcher.launch({ subject: guest }, opening));

    expect(tab.document.body.textContent).toContain(
      "That app is no longer published.",
    );
    expect(tab.location.href).toBe("");
    expect(launcher.error).toBe("That app is no longer published.");
  });

  it("shows how the wait is going while the view is prepared", async () => {
    const tab = fakeTab();
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    const seen: string[] = [];
    api.startReady.mockImplementation(async (_context, _body, onPreparing) => {
      onPreparing({ status: "preparing", preparation: "queued" }, 4000);
      seen.push(tab.document.body.textContent ?? "");
      onPreparing({ status: "preparing", preparation: "running" }, 5000);
      seen.push(tab.document.body.textContent ?? "");
      return {
        started: {
          id: "session-1",
          token: "secret",
          subject: { publication_id: "app-1" },
        },
        ready: { status: "ready", app_path: "/a/token" },
      };
    });

    await act(() => launcher.launch({ subject: guest }, opening));

    expect(seen[0]).toContain(
      "Waiting for a worker to prepare their view. 4 s",
    );
    expect(seen[1]).toContain("Preparing what they can see. 5 s");
    expect(tab.location.href).toMatch(/^\/a\/token#view-as=/);
  });

  it("views a session without an app in this tab and opens none", async () => {
    const open = vi.spyOn(window, "open");
    readyAs(null, null);

    await act(() =>
      launcher.launch({ subject: emptySubject("hypothetical_member") }),
    );

    expect(open).not.toHaveBeenCalled();
    expect(api.enterSession).toHaveBeenCalledTimes(1);
  });
});
