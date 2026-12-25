import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiReadScope } from "./readScope";
import { requestApi } from "./transport";

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response("{}", { status: 200 })),
  );
});
afterEach(() => vi.unstubAllGlobals());

it.each([
  "/ontology/entities/batch?project_id=p",
  "/ontology/entities/page?project_id=p",
  "/ontology/entities/relationships/batch?project_id=p",
  "/ontology/entities/timeseries-snapshot/batch?project_id=p",
  "/ontology/relationships/traverse?project_id=p",
  "/ontology/identifiers/resolve?project_id=p",
  "/ontology/dependencies?project_id=p",
  "/network/geo/tracks",
])("keeps the read scope for the read-only POST %s", async (path) => {
  const before = apiReadScope();
  await requestApi("", path, { method: "POST" });
  expect(apiReadScope()).toBe(before);
});

it("invalidates reads around a write", async () => {
  const before = apiReadScope();
  await requestApi("", "/ontology/entities", { method: "POST" });
  expect(apiReadScope()).toBeGreaterThan(before);
});

it("keeps the read scope for a write its caller marks as preserving reads", async () => {
  const fetchMock = vi.fn<typeof fetch>(
    async () => new Response("{}", { status: 200 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  const before = apiReadScope();

  await requestApi("", "/network/workspaces/w", {
    method: "PATCH",
    body: "{}",
    preservesReads: true,
  });

  expect(apiReadScope()).toBe(before);
  // The marker is the client's own; it never reaches the request.
  expect(fetchMock.mock.calls[0][1]).not.toHaveProperty("preservesReads");
});

const ended = () =>
  new Response(
    JSON.stringify({
      detail: {
        code: "view_as_unavailable",
        message: "This view-as session has ended. Start it again.",
      },
    }),
    { status: 410 },
  );

it("asks the server again when the cache answers a read with a view-as refusal it never asked for", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(ended())
    .mockResolvedValueOnce(new Response("[]", { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);

  const response = await requestApi(
    "",
    "/research/conversations?project_id=p",
    {},
  );

  expect(response.status).toBe(200);
  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(fetchMock.mock.calls[1][1]).toMatchObject({ cache: "reload" });
});

it("returns the refusal when the server itself still refuses", async () => {
  const fetchMock = vi.fn(async () => ended());
  vi.stubGlobal("fetch", fetchMock);

  const response = await requestApi(
    "",
    "/research/conversations?project_id=p",
    {},
  );

  expect(response.status).toBe(410);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it("never sends a write twice", async () => {
  const fetchMock = vi.fn(async () => ended());
  vi.stubGlobal("fetch", fetchMock);

  await requestApi("", "/research/conversations", { method: "POST" });

  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it("leaves other refusals alone", async () => {
  const fetchMock = vi.fn(
    async () =>
      new Response(JSON.stringify({ detail: "Forbidden" }), { status: 403 }),
  );
  vi.stubGlobal("fetch", fetchMock);

  const response = await requestApi("", "/projects/p/entitlements", {});

  expect(response.status).toBe(403);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

const busy = () =>
  new Response(JSON.stringify({ detail: "The server is busy." }), {
    status: 503,
    headers: { "Retry-After": "2" },
  });

describe("a read the server refused as busy", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    // The midpoint of the jitter: every wait is exactly what Retry-After named.
    vi.spyOn(Math, "random").mockReturnValue(0.5);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.mocked(Math.random).mockRestore();
  });

  it("is asked again after the wait the server named", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(busy())
      .mockResolvedValueOnce(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const pending = requestApi("", "/ontology/entities/e", {});
    await vi.advanceTimersByTimeAsync(1_999);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect((await pending).status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("gets two more tries, then the refusal is returned", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => busy());
    vi.stubGlobal("fetch", fetchMock);

    const pending = requestApi("", "/ontology/entities/e", {});
    await vi.advanceTimersByTimeAsync(10_000);
    expect((await pending).status).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("is never a write: a write is sent once, busy or not", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => busy());
    vi.stubGlobal("fetch", fetchMock);

    expect(
      (await requestApi("", "/ontology/entities", { method: "POST" })).status,
    ).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("names a wait: a 503 without one is an outage, not shed load", async () => {
    const fetchMock = vi.fn<typeof fetch>(
      async () => new Response("{}", { status: 503 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    expect((await requestApi("", "/ontology/entities/e", {})).status).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("is returned at once when the server names a longer wait than a read is held for", async () => {
    const fetchMock = vi.fn<typeof fetch>(
      async () =>
        new Response("{}", { status: 503, headers: { "Retry-After": "15" } }),
    );
    vi.stubGlobal("fetch", fetchMock);

    expect((await requestApi("", "/proposals", {})).status).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("stops waiting when the caller aborts the read", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => busy());
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    const pending = requestApi("", "/ontology/entities/e", {
      signal: controller.signal,
    });
    const rejected = expect(pending).rejects.toThrow("left the page");
    await vi.advanceTimersByTimeAsync(0);
    controller.abort(new DOMException("left the page", "AbortError"));

    await rejected;
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
