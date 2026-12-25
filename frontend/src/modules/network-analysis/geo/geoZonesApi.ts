/**
 * The geofence read: shapes the pane can draw, for a viewport.
 *
 * The route is ``POST /network/geo/structures`` -- a POST because the query is
 * a box and a type filter rather than an identifier, which is the same shape
 * ``region-select`` and ``tracks`` already use.
 *
 * BBOX IS THE FILTER, and unlike the tracks route that is deliberate rather
 * than a compromise: a track is an oracle a caller could probe, so it takes ids
 * only, while a polygon's extent IS the answer being drawn and region-select
 * already serves shapes under the same policy.
 *
 * TWO NUMBERS COME BACK THAT THE PANE IS OBLIGED TO USE. ``total`` is how many
 * matched before the cap and ``truncated`` says the cap was hit -- and the
 * server has nowhere to say either. A zone that exists and is not drawn reads
 * to an operator as "there is no fence here", which is a claim this map must
 * never make silently.
 */

import { apiFetch } from "@/api/client";

/** GeoJSON, as the server emits it: parsed from WKT once on the server so no
 *  client has to, and handed to a MapLibre source UNMODIFIED. Nothing here
 *  simplifies, reprojects or re-closes a ring -- any transform applied would be
 *  a difference between the boundary DRAWN and the boundary the rules
 *  EVALUATE, which is the one thing a geofence renderer may not introduce. */
export interface GeoJsonGeometry {
  type: "Polygon" | "MultiPolygon" | "LineString" | "MultiLineString";
  coordinates: unknown;
}

export interface GeoStructure {
  entity_id: string;
  entity_type: string;
  label: string;
  /** The DISCRIMINATOR, switched on rather than the GeoJSON type: a fill paint
   *  on a line draws nothing and reports no error, so the day corridors arrive
   *  as lines the branch here must already exist. */
  geometry_kind: "polygon" | "line";
  geometry: GeoJsonGeometry;
  bounds: [number, number, number, number];
  /** ``inclusion`` | ``exclusion`` | ``dwell`` | ``corridor``, or absent.
   *
   *  OPTIONAL AND NOT DEFAULTED. The route carries it for a geofence, but this
   *  route serves any geometry-bound object and a non-fence has no zone kind.
   *  A default of "inclusion" would have the map asserting a permission the
   *  ontology never declared. */
  zone_kind?: string | null;
  /** WHERE IN THE STACK the ontology wants this painted, from the type's
   *  ``geo_binding.draw_order``. Higher paints later, so higher is nearer the
   *  viewer. Absent on an older server, which reads as 0 and leaves the
   *  size-based default in charge. */
  draw_order?: number;
  /** WHEN the shape holds: the entity's valid window in epoch seconds, null
   *  or absent = unbounded on that side. A zone outside the playhead is not
   *  drawn, the same rule the marks follow. */
  valid_from?: number | null;
  valid_to?: number | null;
  /** HOW HIGH the type's ``geo_binding`` raises this shape, in metres above
   *  the ground (top and bottom), or null/absent to draw it flat. Converted
   *  from the declared unit on the server. Polygons only. */
  extrusion?: { height_m: number; base_m: number } | null;
  /** WHAT IT IS COLOURED BY, from the type's ``geo_binding``: the property,
   *  its scale, and this shape's reading of it (null = no readable value). */
  color?: GeoStructureColor | null;
}

interface GeoStructureColor {
  property: string;
  scale: "categorical" | "numeric";
  value: string | number | null;
}

export interface GeoStructuresResult {
  structures: GeoStructure[];
  /** Shapes the caller may see that were matched, AFTER policy subtraction --
   *  a fence the caller may not see is absent, so the count cannot be used to
   *  infer that one exists. Every shape read, across pages. */
  total: number;
  /** True only when more shapes exist than this client will hold
   *  (``MAX_GEO_STRUCTURES``); every server page below that is read. */
  truncated: boolean;
  limit: number;
}

/** The most shapes the map reads. The server answers in pages of at most 5,000
 *  and every page is read up to this many; past it the map says so rather than
 *  drawing a partial world without a word. */
export const MAX_GEO_STRUCTURES = 50_000;

interface GeoStructuresPage {
  structures: GeoStructure[];
  total?: number;
  truncated?: boolean;
  limit?: number;
  next_after?: string | null;
}

export interface FetchGeoStructuresArgs {
  projectId: string;
  bbox: [number, number, number, number];
  entityTypes?: string[] | null;
  limit?: number;
  signal?: AbortSignal;
}

export async function fetchGeoStructures({
  projectId,
  bbox,
  entityTypes = null,
  limit = 5000,
  signal,
}: FetchGeoStructuresArgs): Promise<GeoStructuresResult> {
  const structures: GeoStructure[] = [];
  let after: string | undefined;
  let truncated = false;
  for (;;) {
    const body: GeoStructuresPage | null = await apiFetch<GeoStructuresPage | null>(
      "/network/geo/structures",
      {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          bbox,
          entity_types: entityTypes,
          limit,
          after,
        }),
        signal,
      },
    );
    // A body this build does not understand draws no more zones rather than
    // throwing: the pane has a legible map without them, and a route that
    // answered something unexpected is not a reason to take the map down.
    if (!body || !Array.isArray(body.structures)) break;
    structures.push(...body.structures);
    // The server names a cursor only when more rows follow.
    after = body.next_after ?? undefined;
    if (after === undefined) break;
    if (structures.length >= MAX_GEO_STRUCTURES) {
      truncated = true;
      break;
    }
  }
  return { structures, total: structures.length, truncated, limit };
}

/** The entity types the map draws as shapes, as the server decides them
 *  (``GET /network/geo/shape-types``). The structures route answers exactly
 *  these types when the caller names none, so the map can hold their dots
 *  back until their shapes are drawn. */
export async function fetchGeoShapeTypes({
  projectId,
  signal,
}: {
  projectId: string;
  signal?: AbortSignal;
}): Promise<string[]> {
  const params = new URLSearchParams({ project_id: projectId });
  const body = await apiFetch<{ entity_types?: unknown } | null>(
    `/network/geo/shape-types?${params}`,
    { signal },
  );
  const types = body?.entity_types;
  if (!Array.isArray(types) || !types.every((type) => typeof type === "string")) {
    throw new Error("The shape-types answer is not a list of type names.");
  }
  return types;
}
