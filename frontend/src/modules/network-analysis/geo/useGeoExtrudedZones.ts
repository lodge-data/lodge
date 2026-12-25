import { useCallback, useMemo } from "react";
import type { MutableRefObject } from "react";
import type { Layer } from "@deck.gl/core";
import type { Map as MapLibreMap } from "maplibre-gl";

import {
  createExtrudedZoneLayer,
  extrudedZoneData,
  isExtrudedStructure,
  zoneColorByEntity,
} from "./geoExtrudedZones";
import type { ZoneEntityColor } from "./geoZoneLayer";
import type { GeoStructure } from "./geoZonesApi";
import { groundHeightAt, terrainGround } from "./useGeoTerrainElevations";

export interface GeoExtrudedZonesArgs {
  mapRef: MutableRefObject<MapLibreMap | null>;
  /** The shapes drawn at the playhead. */
  structures: readonly GeoStructure[];
  /** Bumps when the drawn ground settles; footprints are re-seated on it. */
  groundRevision: number;
  /** Ground for a footprint the terrain mesh has not answered for yet. */
  scenePlaneMetres: number;
  /** The colour each entity's mark wears, for shapes with no colour-by. */
  entityColor: ZoneEntityColor | undefined;
  /** Selects a raised shape's entity, or undefined when clicks must not. */
  onSelect: ((entityId: string) => void) | undefined;
}

export interface GeoExtrudedZones {
  /** The shapes MapLibre still draws flat: everything not raised. */
  flatStructures: GeoStructure[];
  /** Zone colour by entity: the declared colour-by first, then the mark's. */
  zoneColor: ZoneEntityColor;
  /** The raised shapes, or null when there are none. */
  layer: Layer | null;
}

/**
 * Split the drawable shapes into flat fills (MapLibre) and raised solids
 * (deck), and resolve each shape's colour once for both.
 *
 * Geometry and colour are separate inputs to the solids: a recolour (a scene
 * rebuild re-keys the mark colours) re-uploads one colour attribute, while
 * only new shapes or newly settled ground re-seat and re-tessellate them.
 */
export function useGeoExtrudedZones({
  mapRef,
  structures,
  groundRevision,
  scenePlaneMetres,
  entityColor,
  onSelect,
}: GeoExtrudedZonesArgs): GeoExtrudedZones {
  const colorBy = useMemo(() => zoneColorByEntity(structures), [structures]);
  const zoneColor = useCallback<ZoneEntityColor>(
    (entityId) => colorBy.get(entityId) ?? entityColor?.(entityId) ?? null,
    [colorBy, entityColor],
  );
  const flatStructures = useMemo(
    () => structures.filter((structure) => !isExtrudedStructure(structure)),
    [structures],
  );
  const data = useMemo(() => {
    // Re-seated each time the drawn ground settles, read from the map itself.
    void groundRevision;
    const map = mapRef.current;
    const ground = map ? terrainGround(map) : null;
    return extrudedZoneData({
      structures,
      groundAt: (location) => (ground ? groundHeightAt(ground, location) : null),
      fallbackGround: scenePlaneMetres,
    });
  }, [groundRevision, mapRef, scenePlaneMetres, structures]);
  const layer = useMemo(
    () => createExtrudedZoneLayer({ data, colorFor: zoneColor, onSelect }),
    [data, onSelect, zoneColor],
  );
  return { flatStructures, zoneColor, layer };
}
