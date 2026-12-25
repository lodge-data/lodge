/**
 * Elevation transforms shared by every deck layer in the geographic pane.
 *
 * ``@deck.gl/mapbox`` already reads MapLibre's terrain height into the
 * viewport's camera position. A vertex carrying an absolute DEM elevation
 * therefore needs the identity matrix. Subtracting ``transform.elevation``
 * applies that camera correction twice and projected the Golden marker roughly
 * 1,700 metres underground when the map was pitched.
 *
 * Vertices without an elevation are different: their z value is zero, so the
 * flat-plane matrix raises them to the terrain height under the camera until a
 * local sample is available. Known and unknown values remain split because a
 * layer has one model matrix.
 *
 * Marks sit exactly ON the ground. They never depth-test against the city or
 * the terrain (see ``geoDepth``), so nothing can swallow them, and any lift
 * above the surface is pure error: 24 m read as a dot 18 px off its street at
 * zoom 16 and 58 px up the screen under pitch.
 */

/** Column-major identity, deck's expected matrix shape. */
const IDENTITY: readonly number[] = [
  1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1,
];

/** Absolute DEM elevations are already in deck's LNGLAT coordinate contract. */
export function geoElevationModelMatrix(
  scenePlaneMetres: number,
): readonly number[] {
  void scenePlaneMetres;
  return IDENTITY;
}

export interface GeoElevationSplit {
  /** Per node: 1 where an elevation is known, 0 where it is not. */
  known: Uint8Array;
  knownCount: number;
  unknownCount: number;
}

/**
 * Which nodes have a ground elevation.
 *
 * A node is known when its elevation is a finite number. NaN is the format's
 * unknown, and an absent array -- a v7 artifact, or a projection built before
 * the elevation pass ran -- makes every node unknown, which draws exactly the
 * map that shipped yesterday.
 */
export function splitGeoElevation(
  nodeZ: Float32Array,
  nodeCount: number,
): GeoElevationSplit {
  const known = new Uint8Array(nodeCount);
  let knownCount = 0;
  const available = Math.min(nodeCount, nodeZ.length);
  for (let index = 0; index < available; index += 1) {
    if (Number.isFinite(nodeZ[index])) {
      known[index] = 1;
      knownCount += 1;
    }
  }
  return { known, knownCount, unknownCount: nodeCount - knownCount };
}

/**
 * Write absolute ground elevation into a position buffer.
 *
 * In place, on the buffer the scene has just allocated, because the alternative
 * is a second Float64Array the size of the window for a value that is written
 * once and never changes.
 *
 * An unknown elevation writes 0 rather than NaN. NaN would propagate through
 * the projection and the mark would not be drawn AT ALL -- silently, since a
 * mark that is not drawn looks like an entity that is not there.
 *
 * Zero altitude is sea level, not the scene plane. Unknown marks therefore use
 * the scene fallback matrix instead of a literal zero altitude. At Golden,
 * where the plane is 1,730 m, a mark with z = 0 projected 208 px below the
 * terrain at pitch 70 because deck interprets z as absolute altitude.
 *
 * Known values are written independently. The renderer splits known and
 * unknown marks into layers with different matrices, so one missing sample no
 * longer forces every sampled mark off the terrain.
 */
export function writeGeoElevations(
  positions: Float64Array,
  nodeZ: Float32Array,
  nodeCount: number,
): void {
  const available = Math.min(nodeCount, nodeZ.length);
  for (let index = 0; index < available; index += 1) {
    const elevation = nodeZ[index];
    if (Number.isFinite(elevation)) {
      positions[index * 3 + 2] = elevation;
    }
  }
}

/**
 * The matrix for a pane drawing FLAT, where some elevation is unknown.
 *
 * Raises zero-altitude vertices from sea level to the camera's local terrain
 * plane. This is an interim placement for tracks and unsampled marks; sampled
 * marks carry absolute ground with {@link geoElevationModelMatrix}.
 */
export function geoFlatPlaneMatrix(
  scenePlaneMetres: number,
): readonly number[] {
  if (!Number.isFinite(scenePlaneMetres) || scenePlaneMetres === 0) {
    return IDENTITY;
  }
  const matrix = [...IDENTITY];
  matrix[14] = scenePlaneMetres;
  return matrix;
}

/** The one MapLibre method every terrain sample goes through. */
export interface TerrainElevationReader {
  queryTerrainElevation: (location: [number, number]) => number | null;
}

/**
 * Sample the loaded terrain mesh at a coordinate, or ``null`` when it cannot.
 *
 * MapLibre picks ONE query zoom for the whole viewport (the finest covering
 * tile, capped at its internal 22) and then reads whatever DEM ancestor it
 * holds for the sampled point. When that ancestor is 18 or more levels
 * coarser -- a z22 foreground tile at steep pitch over a z4 DEM -- the
 * tile-to-DEM scale ``EXTENT << dz`` overflows a 32-bit shift and ``DEMData``
 * throws ``RangeError("Out of range source coordinates for DEM data")``. None
 * of that is observable through the public API, so the seam between the pane
 * and the CPU query is the one place to absorb it. A missing sample is
 * ordinary here (every caller has a fallback), so a range error is answered as
 * ``null`` like any other gap instead of unmounting the pane. Anything else
 * MapLibre throws is a real fault and propagates.
 */
export function sampleTerrainElevation(
  reader: TerrainElevationReader | null | undefined,
  location: [number, number],
): number | null {
  if (!reader) return null;
  try {
    const elevation = reader.queryTerrainElevation(location);
    return typeof elevation === "number" && Number.isFinite(elevation)
      ? elevation
      : null;
  } catch (error) {
    if (error instanceof RangeError) return null;
    throw error;
  }
}

