import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));

import {
  TRACK_ENTITY_PAGE_SIZE,
  listTrackEntityIds,
} from "./useGeoTrackEntities";

function pageOf(total: number) {
  return async (path: string) => {
    const params = new URLSearchParams(path.split("?")[1]);
    const offset = Number(params.get("offset"));
    const limit = Number(params.get("limit"));
    return Array.from(
      { length: Math.max(0, Math.min(limit, total - offset)) },
      (_, i) => ({ id: `person-${offset + i}` }),
    );
  };
}

describe("listTrackEntityIds", () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it("reads every entity of a type, past the list route's page size", async () => {
    // 225 alumni, one page of 200: the 25 past the first page used to get no
    // location history at all and were drawn nowhere.
    const total = TRACK_ENTITY_PAGE_SIZE + 25;
    apiFetch.mockImplementation(pageOf(total));
    const ids = await listTrackEntityIds(
      "project-1",
      "person",
      new AbortController().signal,
    );
    expect(ids).toHaveLength(total);
    expect(new Set(ids).size).toBe(total);
    const requested = apiFetch.mock.calls.map(
      ([path]) => new URLSearchParams(String(path).split("?")[1]),
    );
    expect(requested.map((params) => params.get("offset"))).toEqual([
      "0",
      String(TRACK_ENTITY_PAGE_SIZE),
    ]);
    expect(
      requested.every((params) => params.get("include_all") === "true"),
    ).toBe(true);
  });

  it("stops after a short first page and accepts the wrapped list shape", async () => {
    apiFetch.mockResolvedValue({ entities: [{ id: "truck-1" }, { id: 7 }] });
    const ids = await listTrackEntityIds(
      "p",
      "truck",
      new AbortController().signal,
    );
    expect(ids).toEqual(["truck-1"]);
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it("keeps the pages already read when a later page fails", async () => {
    const firstPage = pageOf(TRACK_ENTITY_PAGE_SIZE * 2);
    apiFetch
      .mockImplementationOnce(firstPage)
      .mockRejectedValueOnce(new Error("network"));
    const ids = await listTrackEntityIds(
      "p",
      "person",
      new AbortController().signal,
    );
    expect(ids).toHaveLength(TRACK_ENTITY_PAGE_SIZE);
  });
});
