/**
 * The one place a state becomes a colour.
 *
 * Both the canvas fill and the legend swatch resolve through this, so they
 * cannot disagree. That is not hypothetical tidiness: the pane's existing
 * legend carries a comment about reading ``GRAPH_PALETTE`` from the same
 * module the GPU scene reads, precisely because a legend that re-derives its
 * own swatches is a legend that eventually lies.
 *
 * A state's colour comes from its DECLARATION -- an explicit hex, or its
 * position in the type's declared states list. Never from the window. The
 * existing ``color_property`` dictionary is window-local, so a state resolved
 * that way would change colour as the operator panned, and "stuck" going from
 * red to blue mid-pan is worse than not colouring at all.
 *
 * Tuples are SHARED across every node carrying the same state. At a full
 * window a per-node tuple is a hundred thousand four-element arrays for a
 * scene the GPU receives as bytes anyway.
 */

import { parseCssColor } from "@lodge-labs/gpu-graph";
import { paletteColorAt, type Rgba } from "../nodeColorSource";
import type { GeoObjectStateLegendRow } from "./useGeoObjectStates";

/** Explicit absence while State is the active color channel. */
export const GEO_STATELESS_COLOR: Rgba = [100, 116, 139, 255];

/** Key for a state within a project. States are namespaced by entity type:
 *  two types may both declare ``active`` and mean different things, and may
 *  have declared it at different positions in their own lists. */
export function objectStateKey(entityType: string, state: string): string {
  return `${entityType}::${state}`;
}

export interface ObjectStateColors {
  /** Shared tuple for a state, or null when the legend never mentioned it. */
  colorFor: (entityType: string, state: string) => Rgba | null;
  /** The same resolution the canvas uses, for one legend row. */
  colorForRow: (row: GeoObjectStateLegendRow) => Rgba;
}

/**
 * How long an object has been in its state, drawn on the RIM.
 *
 * Three facts, three channels: state is the fill, dwell is the rim, and the
 * size metric keeps the radius. Folding dwell into the fill would mean a
 * facility's colour answered two questions at once and neither legibly --
 * and it would make the legend swatch a lie, because the swatch can only show
 * one of them.
 *
 * The rim thickens and warms along the band order, so the reading is
 * monotonic: an operator scanning a metro sees "more rim = been there longer"
 * without consulting a key. ``fresh`` and ``steady`` keep the ordinary rim
 * the pane already draws to separate a dot from the basemap -- most objects
 * are in one of those most of the time, and a map where every node shouts is
 * a map where nothing does.
 */
export interface DwellRim {
  color: Rgba | null;
  widthScale: number;
}

const WARM = [234, 179, 8, 255] as Rgba;
const HOT = [239, 68, 68, 255] as Rgba;

export const DWELL_RIMS: Record<string, DwellRim> = {
  fresh: { color: null, widthScale: 1 },
  steady: { color: null, widthScale: 1.35 },
  stale: { color: WARM, widthScale: 1.9 },
  stuck: { color: HOT, widthScale: 2.6 },
};

/** The rim for a band, falling back to the ordinary one for a band this build
 *  has never heard of -- a server that grows a fifth band must not blank the
 *  rims of every node carrying it. */
export function dwellRim(band: string | null | undefined): DwellRim {
  return (band && DWELL_RIMS[band]) || DWELL_RIMS.fresh!;
}

export function buildObjectStateColors(
  legend: readonly GeoObjectStateLegendRow[],
): ObjectStateColors {
  // ``parseCssColor`` is the pane's existing hex reader, and its
  // fallback-taking shape says the whole rule in one line: a declared colour
  // if there is a usable one, the state's declared POSITION otherwise. A
  // malformed hex falls back to a visible colour rather than an invisible
  // node.
  const colorForRow = (row: GeoObjectStateLegendRow): Rgba =>
    parseCssColor(row.color, paletteColorAt(row.palette_index));

  const byKey = new Map<string, Rgba>();
  for (const row of legend) {
    byKey.set(objectStateKey(row.entity_type, row.state), colorForRow(row));
  }

  return {
    colorFor: (entityType, state) =>
      byKey.get(objectStateKey(entityType, state)) ?? null,
    colorForRow,
  };
}
