// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  publicViewAsFragment,
  useConfirmedPublicViewAs,
  type PublicViewAsCheck,
} from "./publicAppViewAs";

const VIEW = {
  token: "secret-token",
  sessionId: "session-1",
  projectId: "project-1",
  tenantId: null,
  label: "Planted label",
  withheld: 0,
};

const session = (overrides: Record<string, unknown> = {}) =>
  new Response(
    JSON.stringify({
      id: "session-1",
      label: "Theo Harlan",
      status: "ready",
      ended_at: null,
      withheld: 2,
      ...overrides,
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );

let container: HTMLDivElement;
let root: Root;
let checks: PublicViewAsCheck[];
let latest: ReturnType<typeof useConfirmedPublicViewAs>;

function Probe() {
  latest = useConfirmedPublicViewAs("link-1");
  checks.push(latest.check);
  return null;
}

async function open(arrived: boolean) {
  if (arrived)
    window.history.replaceState(
      null,
      "",
      `/a/link-1${publicViewAsFragment(VIEW)}`,
    );
  root = createRoot(container);
  await act(async () => {
    root.render(<Probe />);
  });
  return checks.at(-1);
}

beforeEach(() => {
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  checks = [];
});

afterEach(() => {
  act(() => root.unmount());
  window.sessionStorage.clear();
  vi.unstubAllGlobals();
});

describe("a published app opened to view as someone", () => {
  it("runs as the viewer only once the administrator's session confirms it", async () => {
    const fetchMock = vi.fn(async () => session());
    vi.stubGlobal("fetch", fetchMock);

    const settled = await open(true);

    expect(checks[0]).toEqual({ status: "checking" });
    expect(settled).toEqual({
      status: "viewing",
      view: { ...VIEW, label: "Theo Harlan", withheld: 2 },
    });
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain("/view-as/session-1");
  });

  it("ends the session and forgets it", async () => {
    const fetchMock = vi.fn(async () => session());
    vi.stubGlobal("fetch", fetchMock);
    await open(true);

    await act(async () => {
      await latest.end();
    });

    const [url, init] = fetchMock.mock.calls[1] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toContain("/view-as/session-1/end");
    expect(init.method).toBe("POST");
    expect(checks.at(-1)).toEqual({ status: "none" });
    expect(
      window.sessionStorage.getItem("lodge.publicViewAs.link-1"),
    ).toBeNull();
  });

  it("refuses a session that is not the signed-in administrator's", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 403 })),
    );

    const settled = await open(true);

    expect(settled?.status).toBe("refused");
    expect(
      window.sessionStorage.getItem("lodge.publicViewAs.link-1"),
    ).toBeNull();
  });

  it("refuses a session that has ended", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => session({ status: "ended" })),
    );

    expect((await open(true))?.status).toBe("refused");
  });

  it("has nothing to check without a view", async () => {
    expect(await open(false)).toEqual({ status: "none" });
  });
});
