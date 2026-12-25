import { afterEach, describe, expect, it, vi } from "vitest";
import {
  readReturnedToken,
  type PublicAppAccess,
  type SignInEnvironment,
} from "@/modules/app-workspace/publicAppSignIn";
import {
  openAsMember,
  openPublicApp,
  refreshToken,
  type PublicAppSession,
} from "./publicAppSession";

const LINK = `exapp_${"b".repeat(48)}`;
const JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1MSJ9.c2lnbmF0dXJl";
const ACCESS: PublicAppAccess = {
  mode: "signed_in",
  sign_in_url: "https://fans.example.com/sign-in",
  embed_origins: [],
};
const READY = {
  status: "ready" as const,
  manifest: {
    name: "Fans",
    revision: 1,
    bundle: { url: "/b", sha256: "x", integrity: "sha256-x" },
    css: "",
    theme: { mode: "light", tone: "neutral", tokens: {} },
    routes: [],
    access: ACCESS,
  },
  javascript: "export default 1",
};

function session(hash = "", overrides: Partial<PublicAppSession> = {}) {
  const stored = new Map<string, string>();
  const kept = new Map<string, string>();
  const navigate = vi.fn();
  const env: SignInEnvironment = {
    location: {
      origin: "https://lodge.test",
      pathname: `/a/${LINK}`,
      search: "",
      hash,
    },
    history: { state: null, replaceState: vi.fn() },
    storage: {
      getItem: (key) => stored.get(key) ?? null,
      setItem: (key, value) => void stored.set(key, value),
      removeItem: (key) => void stored.delete(key),
    },
    keep: {
      getItem: (key) => kept.get(key) ?? null,
      setItem: (key, value) => void kept.set(key, value),
      removeItem: (key) => void kept.delete(key),
    },
    navigate,
    now: () => 0,
    random: () => "state-1",
  };
  const load = vi.fn();
  const value: PublicAppSession = {
    link: LINK,
    env,
    // Read when opened, after a test has stored the state it issued.
    get returned() {
      return readReturnedToken(LINK, env);
    },
    guestLink: null,
    embed: () => null,
    token: { current: null },
    signal: new AbortController().signal,
    load,
    ...overrides,
  };
  return { value, load, navigate, stored, kept, env };
}

describe("opening a hosted app", () => {
  it("runs an anyone-with-the-link app with no token", async () => {
    const { value, load, navigate } = session();
    load.mockResolvedValue(READY);

    await expect(openPublicApp(value)).resolves.toBe(READY);
    expect(load).toHaveBeenCalledWith(LINK, null, value.signal);
    expect(navigate).not.toHaveBeenCalled();
  });

  it("sends a signed-out user to sign in once, then waits instead of looping", async () => {
    const { value, load, navigate } = session();
    load.mockResolvedValue({ status: "sign_in", access: ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({ status: "loading" });
    expect(navigate).toHaveBeenCalledOnce();

    // Back from the sign-in page with no token: no second automatic redirect.
    await expect(openPublicApp(value)).resolves.toEqual({
      status: "signed_out",
      reason: "required",
      access: ACCESS,
    });
    expect(navigate).toHaveBeenCalledOnce();
  });

  it("keeps a returned token in memory when the app accepts it", async () => {
    const { value, load, stored } = session(
      `#lodge_token=${JWT}&state=state-1`,
    );
    stored.set(`lodge.public-app-sign-in:${LINK}`, "state-1");
    load.mockResolvedValue(READY);

    await expect(openPublicApp(value)).resolves.toBe(READY);
    expect(load).toHaveBeenCalledWith(LINK, JWT, value.signal);
    expect(value.token.current).toBe(JWT);
  });

  it("shows the failure, without redirecting again, when a returned token is refused", async () => {
    const { value, load, navigate, stored } = session(
      `#lodge_token=${JWT}&state=state-1`,
    );
    stored.set(`lodge.public-app-sign-in:${LINK}`, "state-1");
    load.mockResolvedValue({ status: "sign_in", access: ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({
      status: "signed_out",
      reason: "rejected",
      access: ACCESS,
    });
    expect(navigate).not.toHaveBeenCalled();
  });

  it("takes the framing page's token when embedded", async () => {
    const request = vi.fn().mockResolvedValue(JWT);
    const { value, load } = session("", {
      embed: () => ({ request, dispose: vi.fn() }),
    });
    load
      .mockResolvedValueOnce({ status: "sign_in", access: ACCESS })
      .mockResolvedValueOnce(READY);

    await expect(openPublicApp(value)).resolves.toBe(READY);
    expect(request).toHaveBeenCalledWith("initial");
    expect(value.token.current).toBe(JWT);
  });
});

describe("refreshing an expired token", () => {
  it("asks the framing page again", async () => {
    const request = vi.fn().mockResolvedValue(JWT);
    const { value } = session("", {
      embed: () => ({ request, dispose: vi.fn() }),
    });
    const signedOut = vi.fn();

    await expect(refreshToken(value, ACCESS, signedOut)).resolves.toBe(JWT);
    expect(request).toHaveBeenCalledWith("refresh");
    expect(signedOut).not.toHaveBeenCalled();
  });

  it("redirects at most once a minute, then signs the user out", async () => {
    const { value, navigate } = session();
    const signedOut = vi.fn();

    void refreshToken(value, ACCESS, signedOut);
    await Promise.resolve();
    expect(navigate).toHaveBeenCalledOnce();

    await expect(refreshToken(value, ACCESS, signedOut)).resolves.toBeNull();
    expect(navigate).toHaveBeenCalledOnce();
    expect(signedOut).toHaveBeenCalledOnce();
  });
});

describe("opening a hosted app that signs guests in with a Lodge link", () => {
  const GUEST_ACCESS: PublicAppAccess = {
    mode: "guest_link",
    sign_in_url: null,
    embed_origins: [],
    app_name: "Portal",
  };
  const SECRET = "lgl_" + "a".repeat(43);
  const CREDENTIAL = "lgs_" + "b".repeat(43);
  const issued = (): Response =>
    Response.json({
      session: CREDENTIAL,
      expires_at: "2999-01-01T00:00:00Z",
      renewable_until: "2999-03-01T00:00:00Z",
    });

  afterEach(() => vi.unstubAllGlobals());

  it("asks for an email address when nothing identifies the guest", async () => {
    // No Lodge session on this host either.
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 401 })));
    const { value, load, navigate } = session();
    load.mockResolvedValue({ status: "sign_in", access: GUEST_ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({
      status: "signed_out",
      reason: "required",
      access: GUEST_ACCESS,
    });
    expect(navigate).not.toHaveBeenCalled();
  });

  describe("for members of the app's own organization", () => {
    const MEMBER = "lov_" + "m".repeat(43);
    const memberIssued = (): Response =>
      Response.json({ credential: MEMBER, expires_at: "2999-01-01T00:00:00Z" });

    it("opens the app as a member already signed in to Lodge here, not as a guest", async () => {
      const fetchImpl = vi.fn(async () => memberIssued());
      vi.stubGlobal("fetch", fetchImpl);
      const operationToken = { current: null as string | null };
      const { value, load, kept } = session("", { operationToken });
      load.mockResolvedValueOnce({ status: "sign_in", access: GUEST_ACCESS });
      load.mockResolvedValueOnce(READY);

      await expect(openPublicApp(value)).resolves.toBe(READY);

      expect(fetchImpl).toHaveBeenCalledWith(
        "/api/public-app-sessions",
        expect.objectContaining({ credentials: "same-origin" }),
      );
      expect(load).toHaveBeenLastCalledWith(LINK, MEMBER, value.signal);
      expect(value.token.current).toBe(MEMBER);
      expect(operationToken.current).toBe(MEMBER);
      // A member's credential is never kept like a guest session.
      expect(kept.size).toBe(0);
    });

    it.each([
      ["another organization's account", 404],
      ["a broken exchange", 500],
    ])("leaves the guest sign-in on screen for %s", async (_label, code) => {
      vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: code })));
      const { value, load } = session();
      load.mockResolvedValue({ status: "sign_in", access: GUEST_ACCESS });

      await expect(openPublicApp(value)).resolves.toEqual({
        status: "signed_out",
        reason: "required",
        access: GUEST_ACCESS,
      });
      expect(value.token.current).toBeNull();
    });

    it("opens the app once a member signs in on its page, and says when the account may not", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValueOnce(memberIssued()).mockResolvedValue(new Response(null, { status: 404 })),
      );
      const { value, load } = session();
      load.mockResolvedValue(READY);

      await expect(openAsMember(value, GUEST_ACCESS)).resolves.toBe(READY);
      expect(value.token.current).toBe(MEMBER);
      await expect(openAsMember(value, GUEST_ACCESS)).resolves.toBeNull();
    });

    it("renews a member's credential from their Lodge session instead of signing out", async () => {
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValueOnce(memberIssued()).mockResolvedValue(new Response(null, { status: 401 })),
      );
      const { value, kept } = session();
      value.token.current = MEMBER;
      kept.set(`lodge.public-app-guest-session:${LINK}`, "untouched");
      const signedOut = vi.fn();

      await expect(refreshToken(value, GUEST_ACCESS, signedOut)).resolves.toBe(MEMBER);
      expect(signedOut).not.toHaveBeenCalled();
      expect(kept.size).toBe(1);
      await expect(refreshToken(value, GUEST_ACCESS, signedOut)).resolves.toBeNull();
      expect(signedOut).toHaveBeenCalledOnce();
    });
  });

  it("exchanges the link once, keeps the session past the tab until its limit, and opens the app", async () => {
    const fetchImpl = vi.fn(async () => issued());
    vi.stubGlobal("fetch", fetchImpl);
    const { value, load, stored, kept } = session("", { guestLink: SECRET });
    load.mockResolvedValue(READY);

    await expect(openPublicApp(value)).resolves.toBe(READY);

    expect(load).toHaveBeenCalledWith(LINK, CREDENTIAL, value.signal);
    expect(value.token.current).toBe(CREDENTIAL);
    // Kept in storage that outlives the tab, until the server's absolute limit.
    expect(stored.size).toBe(0);
    expect(JSON.parse(kept.get(`lodge.public-app-guest-session:${LINK}`)!)).toEqual({
      session: CREDENTIAL,
      renewableUntil: Date.parse("2999-03-01T00:00:00Z"),
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toContain(`/public-apps/${LINK}/guest/session`);
    expect(JSON.parse(String(init.body))).toEqual({ link: SECRET });
    expect(init.credentials).toBe("omit");
  });

  it("shares a one-use exchange across concurrent page mounts", async () => {
    let complete: ((response: Response) => void) | undefined;
    const fetchImpl = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          complete = resolve;
        }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    const first = session("", { guestLink: SECRET });
    const second = session("", { guestLink: SECRET });
    first.load.mockResolvedValue(READY);
    second.load.mockResolvedValue(READY);
    const pending = [openPublicApp(first.value), openPublicApp(second.value)];
    expect(fetchImpl).toHaveBeenCalledOnce();
    complete!(issued());
    await expect(Promise.all(pending)).resolves.toEqual([READY, READY]);
    expect(first.value.token.current).toBe(CREDENTIAL);
    expect(second.value.token.current).toBe(CREDENTIAL);
  });

  it("reuses the kept session in a new tab, and drops it once the server refuses it", async () => {
    const { value, load, kept } = session();
    kept.set(
      `lodge.public-app-guest-session:${LINK}`,
      JSON.stringify({ session: CREDENTIAL, renewableUntil: 1000 }),
    );
    load.mockResolvedValueOnce(READY);
    await expect(openPublicApp(value)).resolves.toBe(READY);
    expect(load).toHaveBeenCalledWith(LINK, CREDENTIAL, value.signal);

    const again = session();
    again.kept.set(
      `lodge.public-app-guest-session:${LINK}`,
      JSON.stringify({ session: CREDENTIAL, renewableUntil: 1000 }),
    );
    again.load
      .mockResolvedValueOnce({ status: "sign_in", access: GUEST_ACCESS })
      .mockResolvedValueOnce({ status: "sign_in", access: GUEST_ACCESS });
    await expect(openPublicApp(again.value)).resolves.toMatchObject({
      status: "signed_out",
      reason: "required",
    });
    expect(again.kept.size).toBe(0);
  });

  it("says the link did not work, without trusting a session it could not make", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(null, { status: 404 })),
    );
    const { value, load } = session("", { guestLink: SECRET });
    load.mockResolvedValue({ status: "sign_in", access: GUEST_ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({
      status: "signed_out",
      reason: "rejected",
      access: GUEST_ACCESS,
    });
  });

  it("drops a kept session past its absolute limit without asking the server", async () => {
    const { value, load, kept } = session();
    kept.set(
      `lodge.public-app-guest-session:${LINK}`,
      JSON.stringify({ session: CREDENTIAL, renewableUntil: -1 }),
    );
    load.mockResolvedValue({ status: "sign_in", access: GUEST_ACCESS });

    await expect(openPublicApp(value)).resolves.toMatchObject({ status: "signed_out" });
    expect(load).toHaveBeenCalledWith(LINK, null, value.signal);
    expect(kept.size).toBe(0);
  });

  it("reads whether Google sign-in is offered from the sign-in answer", async () => {
    const { loadPublicApp } = await import("./publicAppSession");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          {
            detail: {
              code: "sign_in_required",
              mode: "guest_link",
              app_name: "Portal",
              sign_in_url: null,
              embed_origins: [],
              google_sign_in: true,
            },
          },
          { status: 401 },
        ),
      ),
    );

    await expect(
      loadPublicApp(LINK, null, new AbortController().signal),
    ).resolves.toEqual({
      status: "sign_in",
      access: { ...GUEST_ACCESS, google_sign_in: true, badge: null },
    });
  });

  it("reads the app's badge from the sign-in answer for the build-your-own line", async () => {
    const { loadPublicApp } = await import("./publicAppSession");
    const badge = { referral_code: "lr_0123456789abcdef", app_id: "app-1" };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          {
            detail: {
              code: "sign_in_required",
              mode: "guest_link",
              app_name: "Portal",
              sign_in_url: null,
              embed_origins: [],
              badge,
            },
          },
          { status: 401 },
        ),
      ),
    );

    await expect(
      loadPublicApp(LINK, null, new AbortController().signal),
    ).resolves.toMatchObject({ status: "sign_in", access: { badge } });
  });

  it("keeps the publisher's theme for the sign-in page, and only Lodge's own tokens", async () => {
    const { loadPublicApp } = await import("./publicAppSession");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          {
            detail: {
              code: "sign_in_required",
              mode: "guest_link",
              app_name: "Portal",
              sign_in_url: null,
              embed_origins: [],
              google_sign_in: false,
              theme: {
                mode: "dark",
                tone: "warm",
                tokens: {
                  "--primary": "oklch(0.7 0.2 40)",
                  "--evil": "x",
                  "--ring": 7,
                  "--background": "url(https://tracker.example/p.gif)",
                  "--card": "u\\72l(https://tracker.example/p.gif)",
                },
              },
            },
          },
          { status: 401 },
        ),
      ),
    );

    const loaded = await loadPublicApp(LINK, null, new AbortController().signal);

    expect(loaded).toMatchObject({
      status: "sign_in",
      access: {
        theme: { mode: "dark", tone: "warm", tokens: { "--primary": "oklch(0.7 0.2 40)" } },
      },
    });
    expect(
      loaded.status === "sign_in" && Object.keys(loaded.access.theme?.tokens ?? {}),
    ).toEqual(["--primary"]);
  });

  it("keeps the publisher's logo beside the theme only when it is an inline image", async () => {
    const { loadPublicApp } = await import("./publicAppSession");
    const logo = `data:image/png;base64,${btoa("\x89PNG\r\n\x1a\n")}`;
    const answer = (sent: unknown) =>
      Response.json(
        {
          detail: {
            code: "sign_in_required",
            mode: "guest_link",
            app_name: "Portal",
            sign_in_url: null,
            embed_origins: [],
            google_sign_in: false,
            theme: { mode: "system", tone: "neutral", tokens: {} },
            logo: sent,
          },
        },
        { status: 401 },
      );
    vi.stubGlobal("fetch", vi.fn(async () => answer(logo)));

    const kept = await loadPublicApp(LINK, null, new AbortController().signal);

    expect(kept).toMatchObject({ status: "sign_in", access: { logo } });
    vi.stubGlobal("fetch", vi.fn(async () => answer("https://tracker.example/logo.png")));
    const dropped = await loadPublicApp(LINK, null, new AbortController().signal);
    expect(dropped.status === "sign_in" && "logo" in dropped.access).toBe(false);
  });

  it("shows why a signed-in guest may not read", async () => {
    const { value, load } = session();
    load.mockResolvedValue({
      status: "refused",
      code: "consent_required",
      message: "A parent or guardian must give consent.",
    });

    await expect(openPublicApp(value)).resolves.toMatchObject({
      status: "refused",
      code: "consent_required",
    });
  });
});

describe("opening a hosted app for members of its organization", () => {
  const ORG_ACCESS: PublicAppAccess = {
    mode: "organization",
    sign_in_url: null,
    embed_origins: [],
    app_name: "Scouting",
  };
  const CREDENTIAL = "lov_" + "c".repeat(43);
  const issued = (): Response =>
    Response.json({ credential: CREDENTIAL, expires_at: "2999-01-01T00:00:00Z" });
  const status = (code: number): Response => new Response(null, { status: code });

  afterEach(() => vi.unstubAllGlobals());

  it("exchanges the Lodge session on this host and keeps the credential in memory", async () => {
    const fetchImpl = vi.fn(async () => issued());
    vi.stubGlobal("fetch", fetchImpl);
    const { value, load, stored } = session();
    load.mockResolvedValueOnce({ status: "sign_in", access: ORG_ACCESS });
    load.mockResolvedValueOnce(READY);

    await expect(openPublicApp(value)).resolves.toBe(READY);

    expect(fetchImpl).toHaveBeenCalledWith(
      "/api/public-app-sessions",
      expect.objectContaining({
        method: "POST",
        credentials: "same-origin",
        body: JSON.stringify({ link: LINK }),
      }),
    );
    expect(load).toHaveBeenLastCalledWith(LINK, CREDENTIAL, value.signal);
    expect(value.token.current).toBe(CREDENTIAL);
    // Nothing about the credential is written to storage.
    expect([...stored.values()].join()).not.toContain(CREDENTIAL);
  });

  it("renews an expired Lodge access cookie once before giving up", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(status(401))
      .mockResolvedValueOnce(status(200))
      .mockResolvedValueOnce(issued());
    vi.stubGlobal("fetch", fetchImpl);
    const { value, load } = session();
    load.mockResolvedValueOnce({ status: "sign_in", access: ORG_ACCESS });
    load.mockResolvedValueOnce(READY);

    await expect(openPublicApp(value)).resolves.toBe(READY);

    expect(fetchImpl.mock.calls.map(([url]) => url)).toEqual([
      "/api/public-app-sessions",
      "/api/auth/refresh",
      "/api/public-app-sessions",
    ]);
  });

  it("asks a signed-out member to sign in on the app's own page, never Lodge's", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => status(401)));
    const { value, load, navigate } = session();
    load.mockResolvedValue({ status: "sign_in", access: ORG_ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({
      status: "signed_out",
      reason: "required",
      access: ORG_ACCESS,
    });
    expect(navigate).not.toHaveBeenCalled();
  });

  it("shows the app as unavailable to a member it is hidden from", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => status(404)));
    const { value, load, navigate } = session();
    load.mockResolvedValue({ status: "sign_in", access: ORG_ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({ status: "unavailable" });
    expect(navigate).not.toHaveBeenCalled();
  });

  it("refuses a malformed credential rather than sending it on", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ credential: "not-ours" })));
    const { value, load } = session();
    load.mockResolvedValue({ status: "sign_in", access: ORG_ACCESS });

    await expect(openPublicApp(value)).resolves.toEqual({ status: "failed" });
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("refreshes by exchanging again, and signs out when the Lodge session ended", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(issued()).mockResolvedValue(status(401)),
    );
    const { value } = session();
    const signedOut = vi.fn();

    await expect(refreshToken(value, ORG_ACCESS, signedOut)).resolves.toBe(CREDENTIAL);
    expect(signedOut).not.toHaveBeenCalled();
    await expect(refreshToken(value, ORG_ACCESS, signedOut)).resolves.toBeNull();
    expect(signedOut).toHaveBeenCalledTimes(1);
    expect(value.token.current).toBeNull();
  });
});

describe("optional native identity on an open link", () => {
  const CREDENTIAL = `lov_${"d".repeat(48)}`;
  const LINK_READY = { ...READY, manifest: { ...READY.manifest, access: { ...ACCESS, mode: "link" as const } } };
  afterEach(() => vi.unstubAllGlobals());

  it("uses the actual Lodge exchange for both personalized reads and operation identity", async () => {
    const fetchImpl = vi.fn(async () => Response.json({ credential: CREDENTIAL, expires_at: "2026-10-26T00:00:00Z" }));
    vi.stubGlobal("fetch", fetchImpl);
    const operationToken = { current: null as string | null };
    const { value, load, navigate, stored } = session("", { operationToken });
    load.mockResolvedValue(LINK_READY);
    expect(await openPublicApp(value)).toBe(LINK_READY);
    expect(value.token.current).toBe(CREDENTIAL);
    expect(operationToken.current).toBe(CREDENTIAL);
    expect(load).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledWith("/api/public-app-sessions", expect.objectContaining({ credentials: "same-origin", method: "POST", body: JSON.stringify({ link: LINK }) }));
    expect(navigate).not.toHaveBeenCalled();
    expect([...stored.values()].join()).not.toContain(CREDENTIAL);
  });

  it.each([401, 403, 500])("keeps anonymous link reads open when optional native exchange answers%i", async (status) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status })));
    const operationToken = { current: null as string | null };
    const { value, load, navigate } = session("", { operationToken });
    load.mockResolvedValue(LINK_READY);
    expect(await openPublicApp(value)).toBe(LINK_READY);
    expect(value.token.current).toBeNull();
    expect(operationToken.current).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("does not turn a provider read token into an operation credential", async () => {
    const operationToken = { current: null as string | null };
    const { value, load, stored } = session(`#lodge_token=${JWT}&state=state-1`, { operationToken });
    stored.set(`lodge.public-app-sign-in:${LINK}`, "state-1");
    load.mockResolvedValue(READY);
    await openPublicApp(value);
    expect(value.token.current).toBe(JWT);
    expect(operationToken.current).toBeNull();
  });

  it("clears both native holders after expiry without redirecting a link reader", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 401 })));
    const operationToken = { current: CREDENTIAL as string | null };
    const { value, navigate } = session("", { operationToken });
    value.token.current = CREDENTIAL;
    const signedOut = vi.fn();
    expect(await refreshToken(value, LINK_READY.manifest.access, signedOut)).toBeNull();
    expect(value.token.current).toBeNull();
    expect(operationToken.current).toBeNull();
    expect(signedOut).toHaveBeenCalledOnce();
    expect(navigate).not.toHaveBeenCalled();
  });
});
