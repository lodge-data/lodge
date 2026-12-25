import { afterEach, describe, expect, it, vi } from "vitest";
import { appsPageGuestEndpoints } from "./guestSignInEndpoints";
import { loadGuestSession } from "./publicGuestSignIn";

const LINK = "exapp_aaaaaaaaaaaaaaaa";
const SESSION = `lgs_${"a".repeat(43)}`;

function env() {
  const store = new Map<string, string>();
  return {
    now: () => 1_800_000_000_000,
    navigate: vi.fn(),
    keep: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
      removeItem: (key: string) => void store.delete(key),
    },
  };
}

function respond(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

describe("the Apps page's sign-in routes", () => {
  it("send each step to the organization", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    const browser = env();
    const routes = appsPageGuestEndpoints("acme", browser);
    expect(await routes.continueWithEmail(" ada@example.com ")).toEqual({ status: "accepted" });
    expect(await routes.requestLink("ada@example.com")).toBe("accepted");
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/api/public-apps/guest-apps/acme/continue",
      "/api/public-apps/guest-apps/acme/sign-in-link",
    ]);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ email: "ada@example.com" });
    routes.startGoogle();
    expect(browser.navigate).toHaveBeenCalledWith("/api/public-apps/guest-apps/acme/google");
  });

  it("keep a password sign-in's session for the app it names", async () => {
    const browser = env();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        respond(200, {
          session: SESSION,
          expires_at: "2027-01-01T00:00:00Z",
          renewable_until: "2027-03-01T00:00:00Z",
          link: LINK,
        }),
      ),
    );
    const answer = await appsPageGuestEndpoints("acme", browser).signInWithPassword({
      email: "ada@example.com",
      password: "a long password",
      code: "123456",
    });
    expect(answer.status).toBe("signed_in");
    expect(loadGuestSession(LINK, browser)).toBe(SESSION);
  });

  it("read a code request and a refusal like an app's page does", async () => {
    const routes = appsPageGuestEndpoints("acme", env());
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(respond(401, { detail: { code: "code_required" } })),
    );
    const fields = { email: "ada@example.com", password: "x", code: "" };
    expect(await routes.signInWithPassword(fields)).toEqual({ status: "code_required" });
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(respond(401, { detail: { code: "password_sign_in_failed" } })),
    );
    expect(await routes.signInWithPassword(fields)).toEqual({ status: "refused" });
    // An answer that names no app is not a sign-in.
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        respond(200, { session: SESSION, renewable_until: "2027-03-01T00:00:00Z" }),
      ),
    );
    expect(await routes.signInWithPassword(fields)).toEqual({ status: "failed" });
  });
});
