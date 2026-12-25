import { useEffect, useMemo, useRef, useState } from "react";
import type { MutableRefObject } from "react";
import type { Map as MapLibreMap, MapLayerMouseEvent } from "maplibre-gl";

import type { GeoScene } from "./geoScene";
import {
  GEO_REGION_FILL_LAYER_ID,
  applyGeoRegionFills,
  countEntitiesByRegion,
  ensureGeoRegionLayers,
  loadRegionBoundaries,
  mixedBoundaries,
  regionKindsFor,
  removeGeoRegionLayers,
  splitCountries,
  type GeoRegionKind,
  type GeoRegionLevel,
  type RegionBoundaries,
  type RegionCounts,
  type RegionValues,
  regionEntityIndex,
  regionEntityValues,
  regionLabelCollection,
  syncGeoRegionCountLabels,
} from "./geoRegions";

export interface GeoRegionHover {
  id: string;
  name: string;
  count: number;
  /** The keyed entity's value, on a map keyed to an entity property. */
  value?: number;
  x: number;
  y: number;
}

export interface GeoRegionsState {
  counts: RegionCounts | null;
  /** On a keyed map: region id -> the scene index of the entity that stands
   *  for it. A click on a keyed region selects that entity rather than the
   *  region's members. */
  entityIndex: Map<string, number> | null;
  /** On a keyed map: the values the fills are coloured by, with their range. */
  values: RegionValues | null;
  hovered: GeoRegionHover | null;
  /** The boundaries are still on their way. */
  loading: boolean;
  /** The boundaries could not be fetched; the legend says so instead of
   *  loading forever. */
  failed: boolean;
}

type Loaded = { country?: RegionBoundaries | "failed"; state?: RegionBoundaries | "failed" };

const boundariesOf = (entry: RegionBoundaries | "failed" | undefined): RegionBoundaries | null =>
  entry && entry !== "failed" ? entry : null;

/**
 * Drive the regions mode: fetch the boundary sets the level needs, count the
 * scene into the set the level fills, keep the fills on the map with the
 * counts in feature state, and read the region under the pointer. Off means
 * the fills are removed. Region clicks are the pane's click handler's
 * business (see ``geoRegionAt``), the same way zone clicks are.
 */
export function useGeoRegions({
  mapRef,
  mapReadyToken,
  scene,
  active,
  level,
  zoom,
  theme,
  showCounts,
  regionEntityType = null,
  valueAt = null,
}: {
  mapRef: MutableRefObject<MapLibreMap | null>;
  mapReadyToken: number;
  scene: GeoScene | null;
  active: boolean;
  level: GeoRegionLevel;
  zoom: number;
  theme: "light" | "dark";
  /** Write each filled region's count on it. */
  showCounts: boolean;
  /** Key each region to the entity of this type standing for it (a country
   *  region to its country entity). Null keeps the map a count of entities. */
  regionEntityType?: string | null;
  /** The keyed entity's numeric value by scene index, when the graph carries a
   *  colour property; the fills are coloured by it instead of by count. */
  valueAt?: ((index: number) => number) | null;
}): GeoRegionsState {
  const kinds = regionKindsFor(level, zoom);
  const wantCountry = kinds.includes("country");
  const wantState = kinds.includes("state");
  const [loaded, setLoaded] = useState<Loaded>({});
  const [hovered, setHovered] = useState<GeoRegionHover | null>(null);

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    const wanted: GeoRegionKind[] = [
      ...(wantCountry ? (["country"] as const) : []),
      ...(wantState ? (["state"] as const) : []),
    ];
    for (const kind of wanted) {
      void loadRegionBoundaries(kind)
        .then((boundaries) => {
          if (!cancelled) setLoaded((current) => ({ ...current, [kind]: boundaries }));
        })
        .catch(() => {
          if (!cancelled) setLoaded((current) => ({ ...current, [kind]: "failed" }));
        });
    }
    return () => {
      cancelled = true;
    };
  }, [active, wantCountry, wantState]);

  const country = wantCountry ? boundariesOf(loaded.country) : null;
  const state = wantState ? boundariesOf(loaded.state) : null;
  const failed = (wantCountry && loaded.country === "failed") || (wantState && loaded.state === "failed");
  const ready = (!wantCountry || country !== null) && (!wantState || state !== null);

  // The mixed level's boundary set depends on which countries hold enough of
  // the entities to be split into states. That decision is keyed by its
  // answer, so the set (and the geometry MapLibre holds) is rebuilt only
  // when the split actually changes, not on every scene tick.
  const splitKey = useMemo(() => {
    if (level !== "mixed" || !active || !scene || !country) return "";
    return [...splitCountries(countEntitiesByRegion(scene, country))].sort().join(",");
  }, [active, country, level, scene]);
  const boundaries = useMemo<RegionBoundaries | null>(() => {
    if (!active || !ready) return null;
    if (level === "mixed") {
      return country && state ? mixedBoundaries(country, state, new Set(splitKey.split(",").filter(Boolean))) : null;
    }
    return kinds[0] === "state" ? state : country;
    // ``kinds`` is derived from ``level`` and ``zoom``.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, country, level, ready, splitKey, state, zoom]);
  const counts = useMemo(
    () => (active && scene && boundaries ? countEntitiesByRegion(scene, boundaries) : null),
    [active, boundaries, scene],
  );
  const entityIndex = useMemo(
    () =>
      active && scene && boundaries && counts && regionEntityType
        ? regionEntityIndex(scene, counts, boundaries, regionEntityType)
        : null,
    [active, boundaries, counts, regionEntityType, scene],
  );
  const values = useMemo(
    () => (entityIndex && valueAt ? regionEntityValues(entityIndex, valueAt) : null),
    [entityIndex, valueAt],
  );
  const countsRef = useRef(counts);
  countsRef.current = counts;
  const valuesRef = useRef(values);
  valuesRef.current = values;

  // Geometry once per level, counts as feature state. ``styledata`` puts the
  // layers back after a style swap; there is no ``idle`` listener, because
  // re-asserting layers on every idle repaints the map, which idles again.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !active || !boundaries || !counts) return;
    const apply = () => {
      ensureGeoRegionLayers(map, boundaries, theme);
      applyGeoRegionFills(map, boundaries, counts, values, theme);
    };
    apply();
    map.on("styledata", apply);
    return () => {
      map.off("styledata", apply);
    };
  }, [active, boundaries, counts, mapReadyToken, mapRef, theme, values]);

  // The numbers are one small symbol layer over the fills; toggling them
  // must not re-write feature state for every region.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !active || !boundaries || !counts) return;
    const labels = showCounts ? regionLabelCollection(boundaries, counts, values) : null;
    const apply = () => {
      if (map.getLayer(GEO_REGION_FILL_LAYER_ID)) syncGeoRegionCountLabels(map, labels, theme);
    };
    apply();
    map.on("styledata", apply);
    return () => {
      map.off("styledata", apply);
    };
  }, [active, boundaries, counts, mapReadyToken, mapRef, showCounts, theme, values]);

  // Leaving the mode, or unmounting, takes the fills with it. The style is
  // often mid-mutation at the moment of the switch (the next mode is adding
  // its own layers), so a removal that could not run yet waits for the style
  // to settle rather than leaving the fills and their numbers behind.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || active) return;
    const remove = () => {
      if (!map.isStyleLoaded()) return;
      removeGeoRegionLayers(map);
      map.off("styledata", remove);
      map.off("idle", remove);
    };
    remove();
    map.on("styledata", remove);
    map.on("idle", remove);
    return () => {
      map.off("styledata", remove);
      map.off("idle", remove);
    };
  }, [active, mapRef]);
  useEffect(() => {
    const map = mapRef.current;
    return () => {
      if (map?.isStyleLoaded()) removeGeoRegionLayers(map);
    };
  }, [mapRef]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !active) {
      setHovered(null);
      return;
    }
    const move = (event: MapLayerMouseEvent) => {
      const properties = event.features?.[0]?.properties as
        | { id?: string; name?: string }
        | undefined;
      const count = properties?.id ? countsRef.current?.members.get(properties.id)?.length ?? 0 : 0;
      const value = properties?.id ? valuesRef.current?.values.get(properties.id) : undefined;
      // A keyed region is hoverable by its value; a counted one by its count.
      if (!properties?.id || (value === undefined && count === 0)) {
        setHovered(null);
        map.getCanvas().style.cursor = "";
        return;
      }
      map.getCanvas().style.cursor = "pointer";
      setHovered({
        id: properties.id,
        name: properties.name ?? properties.id,
        count,
        ...(value === undefined ? {} : { value }),
        x: event.point.x,
        y: event.point.y,
      });
    };
    const leave = () => {
      setHovered(null);
      map.getCanvas().style.cursor = "";
    };
    map.on("mousemove", GEO_REGION_FILL_LAYER_ID, move);
    map.on("mouseleave", GEO_REGION_FILL_LAYER_ID, leave);
    return () => {
      map.off("mousemove", GEO_REGION_FILL_LAYER_ID, move);
      map.off("mouseleave", GEO_REGION_FILL_LAYER_ID, leave);
      map.getCanvas().style.cursor = "";
    };
  }, [active, mapReadyToken, mapRef]);

  return {
    counts,
    entityIndex,
    values,
    hovered,
    loading: active && !ready && !failed,
    failed: active && failed,
  };
}
