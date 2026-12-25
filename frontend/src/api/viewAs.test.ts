// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiEnvironmentHeaders, apiFetch } from "./client";
import {
  VIEW_AS_HEADER,
  getViewAs,
  runsAsViewed,
  setViewAs,
  takeEndedViewAsNotice,
} from "./viewAs";
import { endViewAs } from "@/modules/viewAs/api";
import {
  clearPublicViewAs,
  publicViewAsFragment,
  readPublicViewAs,
} from "@/pages/publicAppViewAs";

const VIEW = {
  token: "secret-token",
  sessionId: "session-1",
  projectId: "project-1",
  tenantId: null,
  label: "Theo Harlan",
  withheld: 0,
};

afterEach(() => {
  setViewAs(null);
  window.sessionStorage.clear();
  vi.unstubAllGlobals();
});

describe("view-as requests", () => {
  it("sends the session on project reads but never on administration or sign-in", () => {
    setViewAs(VIEW);

    expect(
      apiEnvironmentHeaders(undefined, "/projects/p").get(VIEW_AS_HEADER),
    ).toBe("secret-token");
    expect(
      apiEnvironmentHeaders(undefined, "/admin/access/projects/p/view-as").has(
        VIEW_AS_HEADER,
      ),
    ).toBe(false);
    expect(
      apiEnvironmentHeaders(undefined, "/auth/me").has(VIEW_AS_HEADER),
    ).toBe(false);
    expect(runsAsViewed("/users/me/locale")).toBe(false);
    expect(runsAsViewed("/users/me")).toBe(false);
    expect(runsAsViewed("/users/members")).toBe(true);
    expect(runsAsViewed("/ontology/entities")).toBe(true);
    expect(runsAsViewed("/admin/pipelines/definitions/d")).toBe(true);
    expect(runsAsViewed("/admin/pipelines/runs?definition_id=d")).toBe(true);
    expect(runsAsViewed("/admin/connectors")).toBe(true);
    expect(runsAsViewed("/admin/pipelinesx")).toBe(false);
    expect(runsAsViewed("/admin/tenants")).toBe(false);
  });

  it("keeps the session in this tab and forgets it when ended", () => {
    setViewAs(VIEW);
    expect(
      JSON.parse(window.sessionStorage.getItem("lodge.viewAs") ?? ""),
    ).toEqual(VIEW);

    setViewAs(null);

    expect(getViewAs()).toBeNull();
    expect(window.sessionStorage.getItem("lodge.viewAs")).toBeNull();
    expect(
      apiEnvironmentHeaders(undefined, "/projects/p").has(VIEW_AS_HEADER),
    ).toBe(false);
  });

  it("attaches the header through apiFetch", async () => {
    setViewAs(VIEW);
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await apiFetch("/projects/p/thing");
    await apiFetch("/admin/access/projects/p/personas");

    const sent = fetchMock.mock.calls.map(
      (call) =>
        new Headers((call as unknown as [string, RequestInit])[1].headers),
    );
    expect(sent[0].get(VIEW_AS_HEADER)).toBe("secret-token");
    expect(sent[1].has(VIEW_AS_HEADER)).toBe(false);
  });
});

describe("a view-as session the server no longer accepts", () => {
  const refuse = (status: number, code: string) =>
    vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            detail: { code, message: "This view-as session has ended." },
          }),
          { status, headers: { "Content-Type": "application/json" } },
        ),
    );

  it("ends in this tab and returns to the administrator's own view of the project", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    setViewAs(VIEW);
    vi.stubGlobal("fetch", refuse(410, "view_as_unavailable"));

    await expect(apiFetch("/projects/p/thing")).rejects.toThrow();
    await vi.waitFor(() =>
      expect(assign).toHaveBeenCalledWith("/projects/project-1"),
    );

    expect(getViewAs()).toBeNull();
    expect(takeEndedViewAsNotice()).toBe("This view-as session has ended.");
    expect(takeEndedViewAsNotice()).toBeNull();
  });

  it("ignores a late refusal of the session this tab already left", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    setViewAs(VIEW);
    let answer: (response: Response) => void = () => undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise<Response>((resolve) => (answer = resolve))),
    );

    const pending = apiFetch("/projects/p/thing").catch(() => undefined);
    const next = { ...VIEW, token: "next-token", sessionId: "session-2" };
    setViewAs(next);
    answer(
      new Response(
        JSON.stringify({
          detail: { code: "view_as_unavailable", message: "Ended." },
        }),
        { status: 410, headers: { "Content-Type": "application/json" } },
      ),
    );
    await pending;
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(getViewAs()).toEqual(next);
    expect(assign).not.toHaveBeenCalled();
  });

  it("keeps the session when the viewed person is only refused one thing", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    setViewAs(VIEW);
    vi.stubGlobal("fetch", refuse(403, "view_as_read_only"));

    await expect(
      apiFetch("/projects/p/thing", { method: "POST" }),
    ).rejects.toThrow();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(getViewAs()).toEqual(VIEW);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("opening a published app as its viewer", () => {
  it("moves the secret out of the address into this tab", () => {
    window.history.replaceState(
      null,
      "",
      `/a/link-1${publicViewAsFragment({ ...VIEW, tenantId: "tenant-1" })}`,
    );

    const read = readPublicViewAs("link-1");

    expect(read).toEqual({
      token: "secret-token",
      sessionId: "session-1",
      projectId: "project-1",
      tenantId: "tenant-1",
      label: "",
      withheld: 0,
    });
    expect(window.location.hash).toBe("");
    expect(readPublicViewAs("link-1")).toEqual(read);
    expect(readPublicViewAs("link-2")).toBeNull();
    clearPublicViewAs("link-1");
    expect(readPublicViewAs("link-1")).toBeNull();
  });

  it("ends the session in the tenant access control was opened in", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await endViewAs({ ...VIEW, tenantId: "tenant-1" });

    const [url, init] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toContain(
      "/admin/access/projects/project-1/view-as/session-1/end",
    );
    expect(new Headers(init.headers).get("X-Tenant-Id")).toBe("tenant-1");
  });
});
