import { afterEach, describe, expect, it, vi } from "vitest";
import { publicFrameFetch, PUBLIC_EMBED_PROJECT } from "./publicAppBridge";
import { publicRouteTable } from "./publicAppRoutes";

const routes = publicRouteTable([
  { method: "GET", path: "/network/basemap/{style}/{source}/{z}/{x}/{y}.png", source_path: "/network/basemap/{project_id}/{style}/{source}/{z}/{x}/{y}.png" },
  { method: "GET", path: "/network/entity/{entity_id}/brief" },
]);
const init = { method: "GET", headers: [], body: null };
const tile = (n: number) => `/network/basemap/${PUBLIC_EMBED_PROJECT}/dark/source/3/${n}/0.png`;
const brief = "/network/entity/22222222-2222-4222-8222-222222222222/brief";
const tick = async () => { for (let n = 0; n < 10; n++) await Promise.resolve(); };
afterEach(() => vi.useRealTimers());

describe("public card scheduling", () => {
  it("serves an interactive card before queued background tiles", async () => {
    const started: string[] = [], releases: (() => void)[] = [];
    const read = publicFrameFetch({ routes, operationRoutes: publicRouteTable([]), sendOperation: vi.fn(), send: async (path) => {
      started.push(path);
      await new Promise<void>((resolve) => releases.push(resolve));
      return Response.json({});
    } });
    const signal = new AbortController().signal;
    const tiles = Array.from({length: 12}, (_, n) => read(tile(n), init, signal));
    await tick();
    const active = started.length;
    expect(active).toBeGreaterThan(0);
    expect(active).toBeLessThan(12);
    const card = read(brief, init, signal);
    releases.shift()!();await tick();
    expect(started[active]).toBe(brief);
    while (releases.length) { releases.splice(0).forEach((release) => release()); await tick(); }
    await Promise.all([...tiles, card]);
  });

  it("releases capacity during tile retry backoff so the full card can load", async () => {
    vi.useFakeTimers();
    const attempts = new Map<string, number>();
    const send = vi.fn(async (path: string) => {
      const attempt = (attempts.get(path) ?? 0) + 1;attempts.set(path, attempt);
      return path !== brief && attempt === 1
        ? new Response("Busy", {status: 429, headers: {"Retry-After":"10"}})
        : Response.json({});
    });
    const read = publicFrameFetch({routes, operationRoutes: publicRouteTable([]), sendOperation: vi.fn(), send});
    const signal = new AbortController().signal;
    const tiles = Array.from({length: 12}, (_, n) => read(tile(n), init, signal));
    await vi.advanceTimersByTimeAsync(0);
    const card = read(brief, init, signal);
    await vi.advanceTimersByTimeAsync(0);
    expect(send.mock.calls.some(([path]) => path === brief)).toBe(true);
    await card;
    await vi.advanceTimersByTimeAsync(10_000);
    await Promise.all(tiles);
    expect([...attempts.values()].filter((count) => count === 2)).toHaveLength(12);
  });
});
