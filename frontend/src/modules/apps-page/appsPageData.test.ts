// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { keptGuestSessions } from "@/modules/app-workspace/publicGuestSignIn";
import {
  loadGuestApps,
  loadMemberApps,
  prepareGuestApp,
  type Keep,
} from "./appsPageData";

const PREFIX = "lodge.public-app-guest-session:";
const LINK_A = "exapp_aaaaaaaaaaaaaaaa";
const LINK_B = "exapp_bbbbbbbbbbbbbbbb";
const SESSION_A = `lgs_${"a".repeat(43)}`;
const SESSION_B = `lgs_${"b".repeat(43)}`;
const NOW = 1_800_000_000_000;

function memoryKeep(entries: Record<string, string>): Keep {
  const store = new Map(Object.entries(entries));
  return {
    now: () => NOW,
    keep: {
      getItem: (key) => store.get(key) ?? null,
      setItem: (key, value) => void store.set(key, value),
      removeItem: (key) => void store.delete(key),
      key: (index) => Array.from(store.keys())[index] ?? null,
      get length() {
        return store.size;
      },
    },
  };
}

function kept(session: string, until = NOW + 60_000): string {
  return JSON.stringify({ session, renewableUntil: until });
}

function respond(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("kept guest sessions", () => {
  it("lists live sessions and clears ended or malformed ones", () => {
    const env = memoryKeep({
      [PREFIX + LINK_A]: kept(SESSION_A),
      [PREFIX + LINK_B]: kept(SESSION_B, NOW - 1),
      [`${PREFIX}not a link`]: kept(SESSION_A),
      "lodge.other": "x",
    });
    expect(keptGuestSessions(env)).toEqual([{ link: LINK_A, session: SESSION_A }]);
    expect(env.keep.getItem(PREFIX + LINK_B)).toBeNull();
  });
});

describe("member apps", () => {
  it("keeps only same-origin app paths and renews the Lodge session once", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(respond(401, {}))
      .mockResolvedValueOnce(respond(200, {}))
      .mockResolvedValueOnce(
        respond(200, {
          organization: "Acme",
          display_name: "Ada",
          email: "ada@acme.test",
          platform: false,
          apps: [
            { id: "1", name: "Schedule", href: `/a/${LINK_A}`, project_name: "Ops" },
            {
              id: "2",
              name: "Planner",
              href: "/projects/11111111-1111-4111-8111-111111111111/apps/22222222-2222-4222-8222-222222222222/run",
            },
            { id: "3", name: "Elsewhere", href: "https://evil.example/a/x" },
            { id: "4", name: "Scheme", href: "javascript:alert(1)" },
          ],
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const loaded = await loadMemberApps();
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/api/apps",
      "/api/auth/refresh",
      "/api/apps",
    ]);
    expect(loaded.status).toBe("signed_in");
    if (loaded.status !== "signed_in") return;
    expect(loaded.directory.platform).toBe(false);
    expect(loaded.directory.section.apps.map((app) => [app.name, app.place])).toEqual([
      ["Schedule", "Ops"],
      ["Planner", null],
    ]);
  });

  it("is signed out when the Lodge session cannot be renewed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(respond(401, {})).mockResolvedValueOnce(respond(401, {})),
    );
    expect(await loadMemberApps()).toEqual({ status: "signed_out" });
  });
});

describe("guest apps", () => {
  it("reads the list with the guest's session and opens each from it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      respond(200, {
        organization: "Acme",
        display_name: "Ada",
        email: "ada@example.com",
        apps: [{ name: "My Stats", description: null, link: LINK_B, logo: null }],
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const section = await loadGuestApps(LINK_A, SESSION_A);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/public-apps/${LINK_A}/guest/apps`);
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe(`Bearer ${SESSION_A}`);
    expect(section?.apps[0]).toMatchObject({
      name: "My Stats",
      href: `/a/${LINK_B}`,
      guest: { fromLink: LINK_A, session: SESSION_A, link: LINK_B },
    });
  });

  it("asks for the app's own session only when the browser holds none", async () => {
    const env = memoryKeep({ [PREFIX + LINK_B]: kept(SESSION_B) });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const guest = { fromLink: LINK_A, session: SESSION_A, link: LINK_B };
    expect(await prepareGuestApp(guest, env)).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();

    const fresh = memoryKeep({});
    fetchMock.mockResolvedValue(
      respond(200, {
        session: SESSION_B,
        expires_at: new Date(NOW + 1000).toISOString(),
        renewable_until: new Date(NOW + 60_000).toISOString(),
      }),
    );
    expect(await prepareGuestApp(guest, fresh)).toBe(true);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/public-apps/${LINK_A}/guest/open`);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ link: LINK_B });
    expect(keptGuestSessions(fresh)).toEqual([{ link: LINK_B, session: SESSION_B }]);

    fetchMock.mockResolvedValue(respond(404, {}));
    expect(await prepareGuestApp(guest, memoryKeep({}))).toBe(false);
  });
});
