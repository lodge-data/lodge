import { describe, expect, it, vi } from "vitest";
import { publicRouteTable } from "./publicAppRoutes";
import { createPublicAppTransport, publicFrameFetch, PUBLIC_EMBED_PROJECT, VISITOR_HEADER } from "./publicAppBridge";

const TOKEN = `exapp_${"a".repeat(48)}`;
const ENTITY = "a0000135-0000-4000-9000-000000000135";
const ROUTES = [
  { method: "GET", path: "/network/entity-scores" },
  { method: "POST", path: "/network/geo/object-states" },
  { method: "GET", path: "/network/basemap/{style}/config", source_path: "/network/basemap/{project_id}/{style}/config" },
  { method: "GET", path: "/network/basemap/{style}/{source}/style/{path:path}", source_path: "/network/basemap/{project_id}/{style}/{source}/style/{path:path}" },
  { method: "GET", path: "/network/geo/overlays/{overlay_id}/{overlay_token}/{z}/{x}/{y}.png", source_path: "/network/geo/overlays/{project_id}/{overlay_id}/{token}/{z}/{x}/{y}.png" },
  { method: "GET", path: "/realtime/operational-map/events", source_path: "/realtime/projects/{project_id}/operational-map/events" },
];

describe("public app frame fetch", () => {
  it.each(["..", "%2e%2e", "%2f", "%5c", "%zz"])(
    "refuses escaped or traversing route parameters: %s",
    (segment) => {
      const table = publicRouteTable(ROUTES);
      expect(table.resolve(
        "GET",
        `/network/basemap/${PUBLIC_EMBED_PROJECT}/light/ofm/style/${segment}/secret`,
      )).toBeNull();
    },
  );

  function frame(responses: Response[] = []) {
    const fetchImpl = vi.fn<typeof fetch>(async () => (responses.shift() ?? Response.json({})).clone());
    const transport = createPublicAppTransport({
      token: TOKEN,
      routes: ROUTES,
      visitorId: "visitor0123456789",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    const send = publicFrameFetch(transport, fetchImpl as unknown as typeof fetch);
    const signal = new AbortController().signal;
    const get = (path: string, init: Partial<{ method: string; body: string }> = {}) =>
      send(
        path,
        {
          method: init.method ?? "GET",
          headers: [["content-type", "application/json"]],
          body: init.body ?? null,
        },
        signal,
      );
    return { fetchImpl, get };
  }

  it("maps the pane's signed-in paths onto the publication's routes", async () => {
    const { fetchImpl, get } = frame();
    await get(`/network/basemap/${PUBLIC_EMBED_PROJECT}/positron/config?project_id=${PUBLIC_EMBED_PROJECT}`);
    await get(
      `/network/basemap/${ENTITY}/positron/ofm/style/styles/positron.json?project_id=${ENTITY}`,
    );
    await get(`/network/geo/overlays/${PUBLIC_EMBED_PROJECT}/radar/t0k3n/4/3/5.png`);
    await get(`/realtime/projects/${PUBLIC_EMBED_PROJECT}/operational-map/events?after=c1`);
    const urls = fetchImpl.mock.calls.map(([url]) => new URL(String(url), "https://lodge.test"));
    expect(urls.map((url) => url.pathname + url.search)).toEqual([
      `/api/public-apps/${TOKEN}/network/basemap/positron/config`,
      // A real project id the pane names is forwarded: the server reads it only
      // when it is an approved source, and answers 404 otherwise.
      `/api/public-apps/${TOKEN}/network/basemap/positron/ofm/style/styles/positron.json?project_id=${ENTITY}`,
      `/api/public-apps/${TOKEN}/network/geo/overlays/radar/t0k3n/4/3/5.png`,
      `/api/public-apps/${TOKEN}/realtime/operational-map/events?after=c1`,
    ]);
    const init = fetchImpl.mock.calls[0][1] as RequestInit;
    expect(init.credentials).toBe("omit");
    expect((init.headers as Record<string, string>)[VISITOR_HEADER]).toBe("visitor0123456789");
  });

  it.each(["GET", "POST"].flatMap((method) => [
    [method, `/connectors/${ENTITY}/credentials`],
    [method, `/connectors/accounts/${ENTITY}/credentials?project_id=${PUBLIC_EMBED_PROJECT}`],
  ]))("refuses native credential management %s %s before any public request", async (method, path) => {
    const { fetchImpl, get } = frame();
    await expect(get(path, { method })).rejects.toThrow("not available in a public app");
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("sends a read-only POST as a POST to its public route", async () => {
    const { fetchImpl, get } = frame();
    const body = JSON.stringify({ project_id: PUBLIC_EMBED_PROJECT, entity_ids: [ENTITY] });
    await get("/network/geo/object-states", { method: "POST", body });
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(new URL(url, "https://lodge.test").pathname).toBe(
      `/api/public-apps/${TOKEN}/network/geo/object-states`,
    );
    expect(init.method).toBe("POST");
    expect(init.body).toBe(body);
  });

  it.each([
    ["GET", "/auth/me"],
    ["POST", "/network/graph/projection/recompute"],
    ["GET", "/network/mappings/abc/graph"],
    ["GET", `/projects/${PUBLIC_EMBED_PROJECT}/files/upload`],
  ])("fails %s %s at once with a message, without a request", async (method, path) => {
    const { fetchImpl, get } = frame();
    await expect(get(path, { method })).rejects.toThrow(
      "This map feature is not available in a public app",
    );
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("reads the platform's locale list as it is", async () => {
    const { fetchImpl, get } = frame();
    await get("/i18n/locales");
    expect(String(fetchImpl.mock.calls[0][0])).toBe("/api/i18n/locales");
  });

  it("waits out a refused request and retries it", async () => {
    const busy = () =>
      new Response(null, { status: 429, headers: { "Retry-After": "0" } });
    const { fetchImpl, get } = frame([busy(), Response.json({ ok: true })]);
    const response = await get("/network/entity-scores");
    expect(response.status).toBe(200);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    const stillBusy = frame([busy(), busy(), busy(), busy()]);
    expect((await stillBusy.get("/network/entity-scores")).status).toBe(429);
    expect(stillBusy.fetchImpl).toHaveBeenCalledTimes(3);
    const noDelay = frame([new Response(null, { status: 429 })]);
    expect((await noDelay.get("/network/entity-scores")).status).toBe(429);
    expect(noDelay.fetchImpl).toHaveBeenCalledOnce();
  });

  it("stops a retry delay when the frame is closed", async () => {
    const controller = new AbortController();
    const send = vi.fn(async () => new Response(null, {
      status: 429, headers: { "Retry-After": "10" },
    }));
    const fetchFrame = publicFrameFetch({ routes: publicRouteTable(ROUTES), operationRoutes: publicRouteTable([]), send, sendOperation: vi.fn() });
    const request = fetchFrame(
      "/network/entity-scores", { method: "GET", headers: [], body: null }, controller.signal,
    );
    const rejected = expect(request).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(() => expect(send).toHaveBeenCalledOnce());
    controller.abort();
    await rejected;
    expect(send).toHaveBeenCalledOnce();
  });

  it("queues a burst instead of sending it at once", async () => {
    let inFlight = 0;
    let peak = 0;
    const fetchImpl = vi.fn(async () => {
      inFlight += 1;
      peak = Math.max(peak, inFlight);
      await new Promise((resolve) => setTimeout(resolve, 5));
      inFlight -= 1;
      return Response.json({});
    });
    const transport = createPublicAppTransport({
      token: TOKEN,
      routes: ROUTES,
      visitorId: null,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    const send = publicFrameFetch(transport);
    const signal = new AbortController().signal;
    await Promise.all(
      Array.from({ length: 20 }, () =>
        send("/network/entity-scores", { method: "GET", headers: [], body: null }, signal),
      ),
    );
    expect(fetchImpl).toHaveBeenCalledTimes(20);
    expect(peak).toBeLessThanOrEqual(8);
  });
});
