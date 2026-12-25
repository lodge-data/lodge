import type { LocalizedText } from "@/lib/i18n";
import { defineSourceText, defineText, localizeText } from "@/lib/i18n";
/**
 * Placement honesty.
 *
 * A map that silently omits entities is the failure this whole feature exists
 * to prevent. Every number the pane can show comes from the artifact header,
 * and every one of them is shown:
 *
 * - ``placed`` / ``unplaceable``: the project-wide split. An operator who has
 *   bound a type and sees 400 dots must be able to learn that 1,204 more
 *   entities of that type could not be placed.
 * - ``by_reason``: the breakdown, which sums to ``unplaceable``. A total with
 *   no breakdown leaves an operator with "1,204 facilities are missing" and no
 *   next step, so each reason names the fix.
 * - ``in_bbox_placed_count`` against the drawn node count: how much of the
 *   current viewport the node budget actually drew. The server caps that probe
 *   (see ``GEO_IN_BBOX_COUNT_CAP``), so a capped value is rendered as a lower
 *   bound rather than as a figure, because printing the cap verbatim would
 *   turn "at least 200,000 in view" into "exactly 200,001 in view".
 */

import { formatNumber } from "@/lib/format";
import type {
  GeoPlacementCounts,
  PackedNetworkBinaryGraph,
} from "../network-binary-format";

/** The shared locale formatter, under the name this module's readers already
 *  call it by. A local ``toLocaleString`` wrapper here was a second, weaker
 *  copy of it: no null guard, and free to drift from every other count in the
 *  product. */
export { formatNumber as formatCount };

/**
 * Mirror of ``GEO_IN_BBOX_COUNT_CAP`` in
 * ``backend/core/network/projections/windows/ranking.py``.
 *
 * The in-view probe stops scanning at the cap and deliberately reads ONE row
 * past it, so a returned count strictly above this means "at least this many",
 * not "this many". The comparison is the whole contract: no ``capped`` flag
 * rides in the header, so a consumer that forgets it reports the cap as an
 * exact figure and a continental viewport over a million placed facilities
 * reads as two hundred thousand.
 */
export const GEO_IN_BBOX_COUNT_CAP = 200_000;

/** Render an in-view count, as a lower bound when the server capped it. */
function formatInViewport(inViewport: number): string {
  return inViewport > GEO_IN_BBOX_COUNT_CAP
    ? `${formatNumber(GEO_IN_BBOX_COUNT_CAP)}+`
    : formatNumber(inViewport);
}

/**
 * Mirrors ``PLACEMENT_REASONS`` in the entity_geo_positions model, plus the
 * synthetic ``unplaced`` bucket the server emits for a bound-type entity with
 * no placement row at all.
 *
 * The ONE translation of these tokens. The binding editor in Ontology Studio
 * reads the same table: two English renderings of one server enum meant an
 * operator could be told "latitude outside -90 to 90" on the map and
 * "latitude outside [-90, 90]" in the editor for the same entity, and only one
 * of them would be updated when the server's reason set changed.
 */
export const PLACEMENT_REASON_LABELS: Record<string, LocalizedText> = {
  missing_property: defineText("Bound property is absent from the entity"),
  non_numeric: defineText("Coordinate value is not a number"),
  latitude_range: defineText("Latitude outside -90 to 90"),
  longitude_range: defineText("Longitude outside -180 to 180"),
  geometry_unparsed: defineText("Geometry is not readable WKT or GeoJSON"),
  geometry_empty: defineText("Geometry parsed but is empty"),
  no_location_history: defineText("No location on record yet"),
  unplaced: defineText("No placement has been resolved yet"),
};

export const PLACEMENT_REASON_FIXES: Record<string, string> = {
  missing_property:
    "Extract or import the bound property, or point the binding at the property that holds it.",
  non_numeric:
    'Coordinates are read strictly. Split combined values such as "43.07, -89.40" into the two bound properties.',
  latitude_range: "Check for latitude and longitude being the wrong way round.",
  longitude_range:
    "Check for latitude and longitude being the wrong way round.",
  geometry_unparsed:
    "Confirm the binding kind matches the stored format: wkt for POLYGON text, geojson for a geometry object.",
  geometry_empty: "The source geometry has no coordinates. Re-import it.",
  no_location_history:
    "This type places each entity at its latest known location. Record a location for the entity and it will be placed.",
  unplaced:
    "Re-run placement for this type, or check that the type's geo binding is still declared.",
};

export type GeoPaneState =
  /** No type in the project declares a geo binding. */
  | "no_binding"
  /** Bindings exist but nothing resolved to a coordinate. */
  | "nothing_placed"
  /** Placements exist but none fall in the current viewport. */
  | "empty_viewport"
  | "ready";

export interface GeoPlacementReasonRow {
  reason: string;
  label: string;
  fix: string;
  count: number;
}

export interface GeoPlacementSummary {
  state: GeoPaneState;
  placed: number;
  unplaceable: number;
  /** ``placed + unplaceable``: entities whose type declares a binding. */
  placeable: number;
  /** Placed entities inside the served viewport, before the node budget.
   *  A LOWER BOUND, not a figure, when ``inViewportCapped`` is set. */
  inViewport: number | null;
  /** The server stopped counting at ``GEO_IN_BBOX_COUNT_CAP``, so the true
   *  in-view total is at least ``inViewport`` and may be far larger. */
  inViewportCapped: boolean;
  /** Nodes the artifact actually carries, in-view plus hydrated counterparts. */
  drawn: number;
  /** True when the viewport holds more placed entities than were drawn. */
  sampled: boolean;
  reasons: GeoPlacementReasonRow[];
  /** ``by_reason`` was absent, so the total cannot be broken down. Window
   *  artifacts do not pay for the breakdown per viewport. */
  reasonsAvailable: boolean;
  /** A window for a different viewport is in flight, so every number here
   *  describes the viewport that is still drawn rather than the one being
   *  looked at. Presenting them as current is how a pane that is merely slow
   *  reads as a pane that is wrong. */
  pending: boolean;
  headline: string;
}

function reasonRows(counts: GeoPlacementCounts | undefined) {
  const byReason = counts?.byReason;
  if (!byReason)
    return { rows: [] as GeoPlacementReasonRow[], available: false };
  const rows = Object.entries(byReason)
    .filter(([, count]) => count > 0)
    .map(([reason, count]) => ({
      reason,
      label: localizeText(PLACEMENT_REASON_LABELS[reason] ?? reason),
      fix: PLACEMENT_REASON_FIXES[reason] ?? "",
      count,
    }))
    .sort((left, right) => right.count - left.count);
  return { rows, available: true };
}

export function geoPlacementSummary(
  graph: PackedNetworkBinaryGraph,
  options: { pending?: boolean } = {},
): GeoPlacementSummary {
  const pending = options.pending === true;
  const counts = graph.geoPlacement;
  const placed = counts?.placed ?? 0;
  const unplaceable = counts?.unplaceable ?? 0;
  const placeable = placed + unplaceable;
  const inViewport = graph.inBboxPlacedCount ?? null;
  const drawn = graph.nodeCount;
  const { rows, available } = reasonRows(counts);

  const state: GeoPaneState =
    placeable === 0
      ? "no_binding"
      : placed === 0
        ? "nothing_placed"
        : drawn === 0
          ? "empty_viewport"
          : "ready";
  const inViewportCapped =
    inViewport !== null && inViewport > GEO_IN_BBOX_COUNT_CAP;
  // A capped probe is a sample by construction: the node budget is orders of
  // magnitude below the cap, so "all of them are drawn" can never be true.
  const sampled = inViewport !== null && (inViewportCapped || inViewport > drawn);

  let headline: string;
  if (pending && state !== "no_binding" && state !== "nothing_placed") {
    // Deliberately says nothing about how many are in view. The counts belong
    // to the previous viewport, and the failure this replaces is a pane that
    // spent five seconds asserting "showing all 84 placed entities in view"
    // about a camera the operator had already moved -- slow reading as broken.
    headline = defineSourceText("Loading this view. {value0} of {value1} entities are placeable project-wide.", { value0: formatNumber(placed), value1: formatNumber(placeable) });
  } else if (state === "no_binding") {
    headline = defineSourceText("No entity type in this project declares a geographic binding.");
  } else if (state === "nothing_placed") {
    headline = defineSourceText("0 of {value0} placeable entities resolved to a coordinate.", { value0: formatNumber(placeable) });
  } else if (inViewport === null) {
    headline = defineSourceText("{value0} of {value1} placeable entities are on the map.", { value0: formatNumber(placed), value1: formatNumber(placeable) });
  } else if (sampled) {
    headline = defineSourceText("Showing {value0} of {value1} placed entities in view. {value2} of {value3} are placeable project-wide.", { value0: formatNumber(drawn), value1: formatInViewport(inViewport), value2: formatNumber(placed), value3: formatNumber(placeable) });
  } else {
    headline = defineSourceText("Showing all {value0} placed entities in view. {value1} of {value2} are placeable project-wide.", { value0: formatNumber(inViewport), value1: formatNumber(placed), value2: formatNumber(placeable) });
  }

  return {
    state,
    placed,
    unplaceable,
    placeable,
    inViewport,
    inViewportCapped,
    drawn,
    sampled,
    reasons: rows,
    reasonsAvailable: available,
    pending,
    headline,
  };
}

/** Sanity check on the breakdown. The server derives both from the same
 *  predicate, so a mismatch means the artifact and the counts came from
 *  different reads and the breakdown must not be presented as complete. */
export function reasonsSumMatches(summary: GeoPlacementSummary): boolean {
  if (!summary.reasonsAvailable) return false;
  const total = summary.reasons.reduce((sum, row) => sum + row.count, 0);
  return total === summary.unplaceable;
}

/**
 * Is the artifact on screen for a different camera than the one being fetched?
 *
 * The whole of the pending decision, as a function, because the two ways to
 * get it wrong are both silent. Answer true when the served tile matches and
 * the pane replaces an accurate "showing all N in view" with a vague "loading"
 * for the length of a projection-retry backoff -- the mirror of the bug this
 * exists to fix. Answer false when it does not and the readout goes on
 * describing a viewport the operator has left.
 *
 * A pane with nothing served yet is NOT pending: it shows a spinner, and there
 * are no stale counts to qualify.
 */
export function geoWindowPendingFor(
  servedTileKey: string | null,
  requestedTileKey: string,
): boolean {
  if (servedTileKey === null) return false;
  return servedTileKey !== requestedTileKey;
}
