import { afterEach, describe, expect, it, vi } from "vitest";

import { runGeoPlacement } from "./schemaApi";
import * as client from "@/api/client";

/**
 * A deferred placement pass is only safe because the caller finishes it. These
 * pin the two ways "finishing" can go wrong without anything raising: stopping
 * while entities remain, and looping forever on a cursor that never moves.
 * Either one ends with a map that is quietly wrong, which is the whole failure
 * the placement path exists to avoid.
 */

afterEach(() => {
  vi.restoreAllMocks();
});

function mockPages(pages: Array<{ placed: number; next_cursor: string | null; done: boolean }>) {
  const calls: Array<string | null> = [];
  let index = 0;
  vi.spyOn(client, "apiFetch").mockImplementation((path: string) => {
    const url = new URL(path, "https://example.test");
    calls.push(url.searchParams.get("cursor"));
    const page = pages[index++];
    return Promise.resolve({
      entity_type: "facility",
      placed: page.placed,
      changed: page.placed,
      next_cursor: page.next_cursor,
      done: page.done,
    } as never);
  });
  return calls;
}

describe("runGeoPlacement", () => {
  it("keeps going until the server reports done", async () => {
    const calls = mockPages([
      { placed: 2, next_cursor: "cursor-1", done: false },
      { placed: 2, next_cursor: "cursor-2", done: false },
      { placed: 1, next_cursor: null, done: true },
    ]);

    const progress: number[] = [];
    const placed = await runGeoPlacement("p1", "t1", (n) => progress.push(n));

    expect(placed).toBe(5);
    // First call carries no cursor; each later one carries the previous page's.
    expect(calls).toEqual([null, "cursor-1", "cursor-2"]);
    // Progress is cumulative, so the button can count up rather than restart.
    expect(progress).toEqual([2, 4, 5]);
  });

  it("stops instead of looping when a page is not done but hands back no cursor", async () => {
    // Should not happen -- but without the guard this retries the same slice
    // forever, which in the UI is a button that counts up and never finishes.
    mockPages([{ placed: 2, next_cursor: null, done: false }]);

    const placed = await runGeoPlacement("p1", "t1");

    expect(placed).toBe(2);
  });

  it("reports a single complete page without a second call", async () => {
    const calls = mockPages([{ placed: 3, next_cursor: null, done: true }]);

    expect(await runGeoPlacement("p1", "t1")).toBe(3);
    expect(calls).toHaveLength(1);
  });
});
