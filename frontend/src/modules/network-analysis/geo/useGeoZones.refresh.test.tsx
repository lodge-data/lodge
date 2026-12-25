// @vitest-environment jsdom
/**
 * A refresh must not blank the map.
 *
 * Every live tick bumps the zone read's key. The hook used to show nothing
 * until the new answer landed, so on each tick the parcels, roads and lines
 * vanished and the map fell back to bare points for a second. The previous
 * shapes now stay until the refreshed answer replaces them; only a different
 * project clears them.
 */
import { act } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, expect, it, vi } from "vitest";

import type { GeoStructure } from "./geoZonesApi";
import type { GeoZonesState } from "./useGeoZones";

const fetchGeoStructures = vi.fn();
vi.mock("./geoZonesApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./geoZonesApi")>()),
  fetchGeoStructures: (...args: unknown[]) => fetchGeoStructures(...args),
}));

const { useGeoZones } = await import("./useGeoZones");

const parcel = (entity_id: string): GeoStructure => ({
  entity_id,
  entity_type: "parcel",
  label: entity_id,
  geometry_kind: "polygon",
  geometry: { type: "Polygon", coordinates: [] } as GeoStructure["geometry"],
  bounds: [0, 0, 1, 1],
});

const answer = (ids: string[]) => ({
  structures: ids.map(parcel),
  total: ids.length,
  truncated: false,
  limit: 5000,
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function mount() {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
    .IS_REACT_ACT_ENVIRONMENT = true;
  const seen: { current: GeoZonesState | null } = { current: null };
  function Probe({ projectId, token }: { projectId: string; token: number }) {
    seen.current = useGeoZones({ projectId, enabled: true, refreshToken: token });
    return null;
  }
  const root = createRoot(document.createElement("div"));
  const render = (projectId: string, token: number) =>
    act(async () => root.render(<Probe projectId={projectId} token={token} />));
  const ids = () => seen.current?.structures?.map((s) => s.entity_id) ?? null;
  return { render, ids, unmount: () => act(async () => root.unmount()) };
}

beforeEach(() => fetchGeoStructures.mockReset());

it("keeps the shapes on screen while a live tick re-reads them", async () => {
  const second = deferred<ReturnType<typeof answer>>();
  fetchGeoStructures
    .mockResolvedValueOnce(answer(["a"]))
    .mockReturnValueOnce(second.promise);
  const view = mount();
  try {
    await view.render("p1", 0);
    expect(view.ids()).toEqual(["a"]);

    await view.render("p1", 1);
    expect(view.ids()).toEqual(["a"]);

    await act(async () => second.resolve(answer(["a", "b"])));
    expect(view.ids()).toEqual(["a", "b"]);
  } finally {
    await view.unmount();
  }
});

it("drops the previous project's shapes when the project changes", async () => {
  fetchGeoStructures
    .mockResolvedValueOnce(answer(["a"]))
    .mockReturnValueOnce(new Promise(() => undefined));
  const view = mount();
  try {
    await view.render("p1", 0);
    expect(view.ids()).toEqual(["a"]);

    await view.render("p2", 0);
    expect(view.ids()).toBeNull();
  } finally {
    await view.unmount();
  }
});
