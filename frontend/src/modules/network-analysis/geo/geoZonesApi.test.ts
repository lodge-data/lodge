import { beforeEach, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));

import { MAX_GEO_STRUCTURES, fetchGeoShapeTypes, fetchGeoStructures } from "./geoZonesApi";

function shapes(prefix: string, count: number) {
  return Array.from({ length: count }, (_, i) => ({
    entity_id: `${prefix}${i}`,
    entity_type: "parcel",
    geometry_kind: "polygon",
    geometry: { type: "Polygon", coordinates: [] },
  }));
}

function sentBodies() {
  return apiFetch.mock.calls.map(([, init]) => JSON.parse((init as { body: string }).body));
}

beforeEach(() => {
  apiFetch.mockReset();
});

it("reads every page, continuing from each page's cursor", async () => {
  apiFetch
    .mockResolvedValueOnce({ structures: shapes("a", 3), total: 3, truncated: true, limit: 3, next_after: "a2" })
    .mockResolvedValueOnce({ structures: shapes("b", 3), total: 3, truncated: true, limit: 3, next_after: "b2" })
    .mockResolvedValueOnce({ structures: shapes("c", 1), total: 1, truncated: false, limit: 3, next_after: null });

  const result = await fetchGeoStructures({ projectId: "p", bbox: [-180, -85, 180, 85], limit: 3 });

  expect(result.structures).toHaveLength(7);
  expect(result.total).toBe(7);
  expect(result.truncated).toBe(false);
  const bodies = sentBodies();
  expect(bodies.map((b) => b.after)).toEqual([undefined, "a2", "b2"]);
  expect(bodies.every((b) => b.project_id === "p" && b.limit === 3)).toBe(true);
});

it("stops at the client ceiling and reports it as truncated", async () => {
  const page = 5000;
  apiFetch.mockImplementation(async () => ({
    structures: shapes("x", page),
    total: page,
    truncated: true,
    limit: page,
    next_after: "x",
  }));

  const result = await fetchGeoStructures({ projectId: "p", bbox: [-180, -85, 180, 85] });

  expect(result.truncated).toBe(true);
  expect(result.structures).toHaveLength(MAX_GEO_STRUCTURES);
  expect(apiFetch).toHaveBeenCalledTimes(MAX_GEO_STRUCTURES / page);
});

it("treats a truncated page without a cursor as the last page", async () => {
  apiFetch.mockResolvedValueOnce({ structures: shapes("a", 2), total: 2, truncated: true, limit: 2 });

  const result = await fetchGeoStructures({ projectId: "p", bbox: [-180, -85, 180, 85], limit: 2 });

  expect(result.structures).toHaveLength(2);
  expect(apiFetch).toHaveBeenCalledTimes(1);
});

it("keeps what it read when a later page is not understood", async () => {
  apiFetch
    .mockResolvedValueOnce({ structures: shapes("a", 2), total: 2, truncated: true, limit: 2, next_after: "a1" })
    .mockResolvedValueOnce(null);

  const result = await fetchGeoStructures({ projectId: "p", bbox: [-180, -85, 180, 85], limit: 2 });

  expect(result.structures).toHaveLength(2);
  expect(result.truncated).toBe(false);
});

it("draws nothing when the first answer is not understood", async () => {
  apiFetch.mockResolvedValueOnce({ unexpected: true });

  const result = await fetchGeoStructures({ projectId: "p", bbox: [-180, -85, 180, 85] });

  expect(result).toEqual({ structures: [], total: 0, truncated: false, limit: 5000 });
});

it("reads the shape types for the project", async () => {
  apiFetch.mockResolvedValueOnce({ entity_types: ["geofence", "route", "parcel"] });
  await expect(fetchGeoShapeTypes({ projectId: "p1" })).resolves.toEqual([
    "geofence",
    "route",
    "parcel",
  ]);
  expect(apiFetch.mock.calls[0]?.[0]).toBe("/network/geo/shape-types?project_id=p1");
});

it("refuses a shape-types answer it does not understand, so the map holds nothing", async () => {
  apiFetch.mockResolvedValueOnce({ entity_types: "parcel" });
  await expect(fetchGeoShapeTypes({ projectId: "p1" })).rejects.toThrow();
  apiFetch.mockResolvedValueOnce(null);
  await expect(fetchGeoShapeTypes({ projectId: "p1" })).rejects.toThrow();
});

