import { describe, expect, it, vi } from "vitest";
import { AppApiFailureError } from "./appApiErrors";
import { AppApiJsonBuffer, AppApiRequestError } from "./appApiProxyBridge";
import type { AppRpcRequest } from "./appPreviewProtocol";
import { canonicalJson } from "./appRpcReadCache";
import type { AppEmbeddedNetworkHost } from "./appEmbeddedNetwork";
import {
  base64UrlEncode,
  createPublicAppDispatcher,
  isPublicAppToken,
  MAX_QUERY_BODY_CHARS,
  OUTBOX_UNAVAILABLE_IN_PUBLIC_APP,
  VISITOR_HEADER,
} from "./publicAppBridge";

const TOKEN = `exapp_${"a".repeat(48)}`;
const ENTITY = "a0000135-0000-4000-9000-000000000135";
const ROUTES = [
  { method: "GET", path: "/ontology/effective", source_path: "/projects/{project_id}/ontology/effective" },
  { method: "GET", path: "/ontology/entities/page", source_path: "/ontology/entities/page" },
  { method: "POST", path: "/ontology/entities/page", source_path: "/ontology/entities/page" },
  { method: "GET", path: "/ontology/entities/batch", source_path: "/ontology/entities/batch" },
  { method: "POST", path: "/ontology/entities/batch", source_path: "/ontology/entities/batch" },
  { method: "GET", path: "/ontology/relationships/traverse", source_path: "/ontology/relationships/traverse" },
  { method: "POST", path: "/ontology/relationships/traverse", source_path: "/ontology/relationships/traverse" },
  { method: "GET", path: "/ontology/entities/{entity_id}", source_path: "/ontology/entities/{entity_id}" },
  { method: "GET", path: "/ontology/entities/{entity_id}/timeseries/{property_name}", source_path: "/ontology/entities/{entity_id}/timeseries/{property_name}" },
  { method: "GET", path: "/network/entity-scores", source_path: "/network/entity-scores" },
  { method: "GET", path: "/network/graph/binary", source_path: "/network/graph/binary" },
  { method: "GET", path: "/network/basemap/{style}/config", source_path: "/network/basemap/{project_id}/{style}/config" },
  { method: "GET", path: "/network/basemap/{style}/{source}/style/{path:path}", source_path: "/network/basemap/{project_id}/{style}/{source}/style/{path:path}" },
  { method: "GET", path: "/network/geo/overlays/{overlay_id}/{overlay_token}/{z}/{x}/{y}.png", source_path: "/network/geo/overlays/{project_id}/{overlay_id}/{token}/{z}/{x}/{y}.png" },
  { method: "POST", path: "/network/geo/object-states", source_path: "/network/geo/object-states" },
  { method: "GET", path: "/realtime/operational-map/events", source_path: "/realtime/projects/{project_id}/operational-map/events" },
  { method: "GET", path: "/files/{file_id}/content", source_path: "/projects/{project_id}/files/{file_id}/content" },
  { method: "POST", path: "/files/{file_id}/media-url", source_path: "/projects/{project_id}/files/{file_id}/media-url" },
];

function rpc(method: string, args: unknown): AppRpcRequest {
  return { type: "rpc", id: 1, method, args };
}

function setup(
  response: Response = Response.json({ items: [] }),
  networkHost?: AppEmbeddedNetworkHost,
) {
  const fetchImpl = vi.fn(async () => response.clone());
  const dispatch = createPublicAppDispatcher({
    token: TOKEN,
    routes: ROUTES,
    visitorId: "visitor0123456789",
    networkHost,
    fetchImpl: fetchImpl as unknown as typeof fetch,
  });
  const signal = new AbortController().signal;
  return {
    fetchImpl,
    call: (method: string, args: unknown) => dispatch(rpc(method, args), signal),
  };
}

function requestOf(fetchImpl: ReturnType<typeof vi.fn>) {
  const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
  return { url: new URL(url, "https://lodge.test"), init };
}

describe("public app bridge", () => {
  it("reads a listed route under the public prefix without a credential", async () => {
    const { fetchImpl, call } = setup();
    await expect(
      call("api", {
        method: "GET",
        path: "/ontology/entities/page",
        query: { project_id: "current", entity_type: "person", limit: 5 },
      }),
    ).resolves.toEqual({ items: [] });
    const { url, init } = requestOf(fetchImpl);
    expect(url.pathname).toBe(
      `/api/public-apps/${TOKEN}/ontology/entities/page`,
    );
    expect(url.searchParams.get("project_id")).toBeNull();
    expect(url.searchParams.get("entity_type")).toBe("person");
    expect(init.credentials).toBe("omit");
    expect((init.headers as Record<string, string>)[VISITOR_HEADER]).toBe(
      "visitor0123456789",
    );
  });

  it("maps the SDK's current project and path parameters onto the listed reads", async () => {
    const { fetchImpl, call } = setup();
    await call("api", { path: "/projects/current/ontology/effective" });
    expect(requestOf(fetchImpl).url.pathname).toBe(
      `/api/public-apps/${TOKEN}/ontology/effective`,
    );
    await call("api", {
      path: `/ontology/entities/${ENTITY}/timeseries/score`,
      query: { start: "2026-01-01", end: "2026-02-01" },
    });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it("sends a small read-only POST as a cacheable GET with a canonical q", async () => {
    const { fetchImpl, call } = setup();
    const body = { view: "summary", entity_ids: [ENTITY] };
    await call("api", { method: "POST", path: "/ontology/entities/batch", body });
    const { url, init } = requestOf(fetchImpl);
    expect(init.method).toBeUndefined();
    expect(url.searchParams.get("q")).toBe(base64UrlEncode(canonicalJson(body)));
    expect(canonicalJson(body)).toBe(
      `{"entity_ids":["${ENTITY}"],"view":"summary"}`,
    );
  });

  it("serves the SDK's relationship traversal as a cacheable public read", async () => {
    const { fetchImpl, call } = setup();
    const body = {
      start_entity_ids: [ENTITY],
      relationship_types: ["coaches_team"],
      max_depth: 2,
    };
    await call("api", {
      method: "POST",
      path: "/ontology/relationships/traverse",
      query: { project_id: "current" },
      body,
    });
    const { url } = requestOf(fetchImpl);
    expect(url.pathname).toBe(
      `/api/public-apps/${TOKEN}/ontology/relationships/traverse`,
    );
    expect(url.searchParams.get("q")).toBe(base64UrlEncode(canonicalJson(body)));
  });

  it("keeps reads that would exceed safe proxy URL limits as POST", async () => {
    const { fetchImpl, call } = setup();
    // 160 UUIDs encodes to ~8.3 KiB, which previously fit under 16 KiB and was
    // sent as GET ?q=..., tripping nginx's 8 KiB default header buffer.
    const entity_ids = Array.from({ length: 160 }, () => ENTITY);
    expect(MAX_QUERY_BODY_CHARS).toBeLessThanOrEqual(4_096);
    expect(base64UrlEncode(canonicalJson({ entity_ids })).length).toBeGreaterThan(
      MAX_QUERY_BODY_CHARS,
    );
    await call("api", { method: "POST", path: "/ontology/entities/batch", body: { entity_ids } });
    const { url, init } = requestOf(fetchImpl);
    expect(init.method).toBe("POST");
    expect(url.searchParams.has("q")).toBe(false);
    expect(JSON.parse(init.body as string)).toEqual({ entity_ids });
  });

  it.each([
    ["api", { method: "PATCH", path: "/ontology/entities/page" }],
    ["api", { method: "POST", path: "/ontology/entities" }],
    ["api", { method: "POST", path: "/ontology/operation-runs", approval: "app" }],
    ["api", { path: "/ontology/operation-types" }],
    ["api", { path: "/ontology/entities/not-a-uuid" }],
    ["api", { path: "/ontology/entities/page?x=1" }],
    ["apiUpload", { path: "/files", file: new Blob(["x"]), filename: "x" }],
    ["apiBinary", { path: `/assets/entity/${ENTITY}/avatar` }],
    ["fetch", { url: "https://example.com" }],
    ["call", { name: "anything" }],
    ["networkEmbedMount", {}],
  ])("refuses %s %j without a request", async (method, args) => {
    const { fetchImpl, call } = setup();
    await expect(call(method, args)).rejects.toBeInstanceOf(AppApiRequestError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it.each(["getOutbox", "updateOutbox"])(
    "refuses %s with a code the app can handle and no preview error",
    async (method) => {
      const { fetchImpl, call } = setup();
      const refusal = await call(method, {}).catch((error: unknown) => error);
      expect(refusal).toBeInstanceOf(AppApiFailureError);
      expect(refusal).toMatchObject({
        code: OUTBOX_UNAVAILABLE_IN_PUBLIC_APP,
        status: 403,
        reportAsPreviewError: false,
      });
      expect(fetchImpl).not.toHaveBeenCalled();
    },
  );

  it("passes a 429 through with its retry hint for the SDK to wait out", async () => {
    const refused = new Response(
      JSON.stringify({ detail: { code: "concurrency_exhausted", message: "busy" } }),
      { status: 429, headers: { "Retry-After": "1", "Content-Type": "application/json" } },
    );
    const { call } = setup(refused);
    await expect(call("api", { path: "/ontology/entities/page" })).rejects.toMatchObject({
      status: 429,
      rawDetail: { code: "concurrency_exhausted", retry_after_seconds: 1 },
    });
  });

  it("returns a projected snapshot page as an encoded buffer", async () => {
    const { call } = setup();
    const result = await call("api", {
      method: "GET",
      path: "/ontology/entities/page",
      query: { fields: ["score"], snapshot_as_of: "2026-01-01T00:00:00Z" },
    });
    expect(result).toBeInstanceOf(AppApiJsonBuffer);
  });

  it("answers host-only methods locally", async () => {
    const { fetchImpl, call } = setup();
    await expect(call("refreshData", {})).resolves.toBeNull();
    await expect(call("publishContext", {})).resolves.toBeNull();
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("serves the SDK's insight reads that the workspace serves", async () => {
    const { fetchImpl, call } = setup(Response.json({ rows: [] }));
    await expect(
      call("api", { path: "/network/entity-scores", query: { project_id: "current", limit: 5 } }),
    ).resolves.toEqual({ rows: [] });
    const { url } = requestOf(fetchImpl);
    expect(url.pathname).toBe(`/api/public-apps/${TOKEN}/network/entity-scores`);
    expect(url.searchParams.get("project_id")).toBeNull();
    expect(url.searchParams.get("limit")).toBe("5");
  });

  it("reads the packed graph as bytes with the headers the SDK reads", async () => {
    const bytes = new Uint8Array([1, 2, 3]).buffer;
    const { fetchImpl, call } = setup(
      new Response(bytes, {
        headers: {
          "Content-Type": "application/octet-stream",
          ETag: '"abc"',
          "X-Lodge-Network-Graph-Projection-Status": "fresh",
        },
      }),
    );
    const result = (await call("apiBinary", {
      path: "/network/graph/binary",
      query: { project_id: "current", max_nodes: 10 },
    })) as { status: number; buffer: ArrayBuffer; headers: Record<string, string | null> };
    expect(result.status).toBe(200);
    expect(new Uint8Array(result.buffer)).toEqual(new Uint8Array([1, 2, 3]));
    expect(result.headers.etag).toBe('"abc"');
    expect(result.headers["x-lodge-network-graph-projection-status"]).toBe("fresh");
    const { url } = requestOf(fetchImpl);
    expect(url.pathname).toBe(`/api/public-apps/${TOKEN}/network/graph/binary`);
    expect(url.searchParams.get("project_id")).toBeNull();
  });

  it("answers a graph still being built as the SDK's preparing status", async () => {
    const { call } = setup(Response.json({ message: "preparing" }, { status: 202 }));
    await expect(call("apiBinary", { path: "/network/graph/binary" })).resolves.toMatchObject({
      status: 202,
    });
  });

  it("reads authorized project file bytes and returns an empty buffer on 404", async () => {
    const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47]).buffer;
    const { fetchImpl, call } = setup(
      new Response(bytes, { headers: { "Content-Type": "image/png" } }),
    );
    const result = (await call("apiBinary", {
      path: `/projects/current/files/${ENTITY}/content`,
      query: {},
    })) as { status: number; buffer: ArrayBuffer; contentType: string };
    expect(result.status).toBe(200);
    expect(result.contentType).toBe("image/png");
    expect(new Uint8Array(result.buffer)).toEqual(new Uint8Array([0x89, 0x50, 0x4e, 0x47]));
    const { url } = requestOf(fetchImpl);
    expect(url.pathname).toBe(`/api/public-apps/${TOKEN}/files/${ENTITY}/content`);
    expect(url.searchParams.get("project_id")).toBeNull();

    const missing = setup(Response.json({ detail: "Not found" }, { status: 404 }));
    const notFound = (await missing.call("apiBinary", {
      path: `/projects/current/files/${ENTITY}/content`,
      query: {},
    })) as { status: number; buffer: ArrayBuffer; contentType: string };
    expect(notFound.status).toBe(404);
    expect(notFound.buffer.byteLength).toBe(0);
    expect(notFound.contentType).toBe("");
  });

  it("mints a playback URL as a POST so a video streams instead of crossing the bridge", async () => {
    const minted = {
      url: "/api/media/vm2.token",
      content_type: "video/mp4",
      expires_at: "2026-12-17T03:00:00Z",
    };
    const { fetchImpl, call } = setup(Response.json(minted));
    const result = await call("api", {
      method: "POST",
      path: `/projects/current/files/${ENTITY}/media-url`,
      body: {},
    });
    expect(result).toEqual(minted);
    const { url, init } = requestOf(fetchImpl);
    expect(url.pathname).toBe(`/api/public-apps/${TOKEN}/files/${ENTITY}/media-url`);
    expect(init.method).toBe("POST");
    expect(url.searchParams.get("project_id")).toBeNull();
  });

  it("mounts an embedded network pane on the page's host", async () => {
    const host: AppEmbeddedNetworkHost = {
      mount: vi.fn(),
      layout: vi.fn(),
      configure: vi.fn(),
      command: vi.fn(async () => "done"),
      unmount: vi.fn(),
    };
    const { fetchImpl, call } = setup(undefined, host);
    await expect(
      call("networkEmbedMount", {
        id: "network-1",
        rect: { x: 0, y: 0, width: 300, height: 200 },
        initialView: { graphs: [{ kind: "ontology", view: "geographic" }] },
      }),
    ).resolves.toEqual({ id: "network-1" });
    expect(host.mount).toHaveBeenCalledOnce();
    await expect(
      call("networkEmbedCommand", { id: "network-1", command: { hops: 2 } }),
    ).resolves.toBe("done");
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("recognises only well-formed link tokens", () => {
    expect(isPublicAppToken(TOKEN)).toBe(true);
    expect(isPublicAppToken(`exemb_${"a".repeat(48)}`)).toBe(false);
    expect(isPublicAppToken(`${TOKEN}0`)).toBe(false);
    expect(isPublicAppToken(undefined)).toBe(false);
  });
});

describe("public app bridge for signed-in users", () => {
  const JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1MSJ9.c2lnbmF0dXJl";
  const FRESH = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1MiJ9.ZnJlc2g";

  function signedIn(responses: Response[], refreshed: string | null = FRESH) {
    const fetchImpl = vi.fn(async () => (responses.shift() ?? Response.json({})).clone());
    let current: string | null = JWT;
    const refresh = vi.fn(async () => {
      current = refreshed;
      return refreshed;
    });
    const dispatch = createPublicAppDispatcher({
      token: TOKEN,
      routes: ROUTES,
      visitorId: null,
      credentials: { current: () => current, refresh },
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    const signal = new AbortController().signal;
    return {
      fetchImpl,
      refresh,
      call: (method: string, args: unknown) => dispatch(rpc(method, args), signal),
    };
  }

  const authorizationOf = (fetchImpl: ReturnType<typeof vi.fn>, index: number) =>
    ((fetchImpl.mock.calls[index] as [string, RequestInit])[1].headers as Record<string, string>)
      .Authorization;

  it("attaches the user's token, which the app never handles", async () => {
    const { fetchImpl, call } = signedIn([Response.json({ items: [] })]);

    await call("api", { path: "/ontology/entities/page" });

    expect(authorizationOf(fetchImpl, 0)).toBe(`Bearer ${JWT}`);
  });

  it("retries once with a fresh token after the server refuses one", async () => {
    const { fetchImpl, refresh, call } = signedIn([
      Response.json({ detail: { code: "sign_in_required" } }, { status: 401 }),
      Response.json({ items: [1] }),
    ]);

    await expect(call("api", { path: "/ontology/entities/page" })).resolves.toEqual({
      items: [1],
    });
    expect(refresh).toHaveBeenCalledOnce();
    expect(authorizationOf(fetchImpl, 1)).toBe(`Bearer ${FRESH}`);
  });

  it("stops after one retry, and when the user is signed out", async () => {
    const twice = signedIn([
      Response.json({}, { status: 401 }),
      Response.json({}, { status: 401 }),
    ]);
    await expect(twice.call("api", { path: "/ontology/entities/page" })).rejects.toThrow(
      "Sign in again",
    );
    expect(twice.fetchImpl).toHaveBeenCalledTimes(2);

    const signedOut = signedIn([Response.json({}, { status: 401 })], null);
    await expect(signedOut.call("api", { path: "/ontology/entities/page" })).rejects.toThrow(
      "Sign in again",
    );
    expect(signedOut.fetchImpl).toHaveBeenCalledOnce();
  });

  const MINOR = "a0000146-0000-4000-9000-000000000146";

  it("reports the viewer the server verified, with their keys, record and tiles", async () => {
    const { fetchImpl, call } = signedIn([
      Response.json({
        signed_in: true,
        subject: "u1",
        claims: { email: "a@x.com" },
        guest: {
          id: "g1",
          display_name: "Ada",
          email: "a@x.com",
          is_minor: false,
          method: "sign_in_link",
        },
        keys: [
          {
            dimension: "team",
            dimension_name: "Team",
            kind: "scope",
            value: "coaches",
            name: "Coaches",
            whole_dimension: false,
          },
        ],
        linked_record: { entity_id: "e1", entity_type: "athlete", name: "Ada A." },
        linked_records: [
          { entity_id: "e1", entity_type: "athlete", name: "Ada A." },
          { entity_id: "e2", entity_type: "staff_member", name: "Ada (coach)" },
        ],
        tiles: { "team-view": true, "my-stats": false },
        dependents: [
          { guest_id: MINOR, name: "Kid", relationship: "parent", consent_given: false },
        ],
      }),
    ]);

    await expect(call("viewer", {})).resolves.toEqual({
      signedIn: true,
      subject: "u1",
      user: null,
      claims: { email: "a@x.com" },
      guest: {
        id: "g1",
        displayName: "Ada",
        email: "a@x.com",
        isMinor: false,
        method: "sign_in_link",
      },
      keys: [
        {
          dimension: "team",
          dimensionName: "Team",
          kind: "scope",
          value: "coaches",
          name: "Coaches",
          wholeDimension: false,
        },
      ],
      linkedRecord: { entityId: "e1", entityType: "athlete", name: "Ada A." },
      linkedRecords: [
        { entityId: "e1", entityType: "athlete", name: "Ada A." },
        { entityId: "e2", entityType: "staff_member", name: "Ada (coach)" },
      ],
      tiles: { "team-view": true, "my-stats": false },
      dependents: [
        { guestId: MINOR, name: "Kid", relationship: "parent", consentGiven: false },
      ],
    });
    expect(requestOf(fetchImpl).url.pathname).toBe(`/api/public-apps/${TOKEN}/viewer`);
  });

  it("reports no viewer, and only open tiles, for an anyone-with-the-link app", async () => {
    const { call } = setup(
      Response.json({ signed_in: false, subject: null, claims: {}, tiles: { welcome: true } }),
    );

    await expect(call("viewer", {})).resolves.toEqual({
      signedIn: false,
      tiles: { welcome: true },
      linkedRecords: [],
    });
  });

  it("reports the viewed subject's linked records while an administrator views as them", async () => {
    const { call } = setup(
      Response.json({
        signed_in: false,
        subject: null,
        claims: {},
        tiles: {},
        linked_records: [{ entity_id: "e9", entity_type: "athlete", name: "Kid A." }],
      }),
    );

    await expect(call("viewer", {})).resolves.toEqual({
      signedIn: false,
      tiles: {},
      linkedRecords: [{ entityId: "e9", entityType: "athlete", name: "Kid A." }],
    });
  });

  it("lets a guardian consent for and withdraw consent for a minor", async () => {
    const { fetchImpl, call } = signedIn([
      new Response(null, { status: 204 }),
      new Response(null, { status: 204 }),
    ]);

    await expect(call("guardianConsent", { minorGuestId: MINOR, consent: true })).resolves.toBeNull();
    await expect(call("guardianConsent", { minorGuestId: MINOR, consent: false })).resolves.toBeNull();

    const [grant, withdraw] = fetchImpl.mock.calls as unknown as [string, RequestInit][];
    expect(new URL(grant[0], "https://lodge.test").pathname).toBe(
      `/api/public-apps/${TOKEN}/guardian/consents`,
    );
    expect(JSON.parse(String(grant[1].body))).toEqual({ minor_guest_id: MINOR });
    expect(new URL(withdraw[0], "https://lodge.test").pathname).toBe(
      `/api/public-apps/${TOKEN}/guardian/consents/${MINOR}/revoke`,
    );
    expect(withdraw[1].method).toBe("POST");
  });

  it("refuses guardian consent calls that are not a minor id and a boolean", async () => {
    const { fetchImpl, call } = signedIn([]);

    await expect(call("guardianConsent", { minorGuestId: "../x", consent: true })).rejects.toThrow(
      "setGuardianConsent takes",
    );
    await expect(call("guardianConsent", { minorGuestId: MINOR, consent: "yes" })).rejects.toThrow(
      "setGuardianConsent takes",
    );
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});
