// @vitest-environment jsdom
/**
 * The shape types the map holds dots for, and the hold itself.
 *
 * Unknown types hold nothing, so a failed or slow read can never blank the
 * map. The hold covers a project's first shapes only.
 */
import { act } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { GeoStructure } from "./geoZonesApi";

const fetchGeoShapeTypes = vi.fn();
vi.mock("./geoZonesApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./geoZonesApi")>()),
  fetchGeoShapeTypes: (...args: unknown[]) => fetchGeoShapeTypes(...args),
}));

const { useGeoShapeHold, useGeoShapeTypes } = await import("./useGeoZones");

const parcel: GeoStructure = {
  entity_id: "p1",
  entity_type: "parcel",
  label: "p1",
  geometry_kind: "polygon",
  geometry: { type: "Polygon", coordinates: [] } as GeoStructure["geometry"],
  bounds: [0, 0, 1, 1],
};

function mountProbe<P extends object, R>(hook: (props: P) => R) {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
    .IS_REACT_ACT_ENVIRONMENT = true;
  const seen: { current: R | null } = { current: null };
  function Probe(props: P) {
    seen.current = hook(props);
    return null;
  }
  const root = createRoot(document.createElement("div"));
  return {
    seen,
    render: (props: P) => act(async () => root.render(<Probe {...props} />)),
    unmount: () => act(async () => root.unmount()),
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

beforeEach(() => fetchGeoShapeTypes.mockReset());

describe("useGeoShapeTypes", () => {
  const typesOf = (value: ReadonlySet<string> | null | undefined) =>
    value ? [...value].sort() : value;

  it("is unknown while pending and the server's list once answered", async () => {
    const answer = deferred<string[]>();
    fetchGeoShapeTypes.mockReturnValueOnce(answer.promise);
    const view = mountProbe(useGeoShapeTypes);
    try {
      await view.render({ projectId: "p1", enabled: true });
      expect(view.seen.current).toBeNull();
      await act(async () => answer.resolve(["geofence", "route", "parcel"]));
      expect(typesOf(view.seen.current)).toEqual(["geofence", "parcel", "route"]);
    } finally {
      await view.unmount();
    }
  });

  it("stays unknown when the read fails", async () => {
    fetchGeoShapeTypes.mockRejectedValueOnce(new Error("forbidden"));
    const view = mountProbe(useGeoShapeTypes);
    try {
      await view.render({ projectId: "p1", enabled: true });
      expect(view.seen.current).toBeNull();
    } finally {
      await view.unmount();
    }
  });

  it("drops the previous project's types and reads nothing when disabled", async () => {
    fetchGeoShapeTypes
      .mockResolvedValueOnce(["parcel"])
      .mockReturnValueOnce(new Promise(() => undefined));
    const view = mountProbe(useGeoShapeTypes);
    try {
      await view.render({ projectId: "p1", enabled: true });
      expect(typesOf(view.seen.current)).toEqual(["parcel"]);
      await view.render({ projectId: "p2", enabled: true });
      expect(view.seen.current).toBeNull();
      await view.render({ projectId: "p3", enabled: false });
      expect(fetchGeoShapeTypes).toHaveBeenCalledTimes(2);
    } finally {
      await view.unmount();
    }
  });
});

describe("useGeoShapeHold", () => {

  it("holds while pending and through the answer until released", async () => {
    const view = mountProbe(useGeoShapeHold);
    try {
      await view.render({ enabled: true, structures: null });
      expect(view.seen.current?.holding).toBe(true);
      await view.render({ enabled: true, structures: [parcel] });
      expect(view.seen.current?.holding).toBe(true);
      await act(async () => view.seen.current?.release());
      expect(view.seen.current?.holding).toBe(false);
    } finally {
      await view.unmount();
    }
  });

  it("does not hold again on a refresh, so the fade runs once", async () => {
    const view = mountProbe(useGeoShapeHold);
    try {
      await view.render({ enabled: true, structures: [parcel] });
      await act(async () => view.seen.current?.release());
      await view.render({ enabled: true, structures: [parcel, { ...parcel, entity_id: "p2" }] });
      expect(view.seen.current?.holding).toBe(false);
    } finally {
      await view.unmount();
    }
  });

  it("holds again for a new project, which answers null", async () => {
    const view = mountProbe(useGeoShapeHold);
    try {
      await view.render({ enabled: true, structures: [parcel] });
      await act(async () => view.seen.current?.release());
      await view.render({ enabled: true, structures: null });
      expect(view.seen.current?.holding).toBe(true);
    } finally {
      await view.unmount();
    }
  });

  it("holds nothing when zones are off", async () => {
    const view = mountProbe(useGeoShapeHold);
    try {
      await view.render({ enabled: false, structures: null });
      expect(view.seen.current?.holding).toBe(false);
    } finally {
      await view.unmount();
    }
  });
});
