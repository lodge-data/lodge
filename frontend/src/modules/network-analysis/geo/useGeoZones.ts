/**
 * The geofences on the map, and what the pane must say about the ones it is
 * not drawing.
 *
 * FETCHED ONCE PER PROJECT, FOR THE WHOLE WORLD, not per viewport. That is the
 * decision worth explaining, because a viewport fetch is the obvious shape and
 * it is wrong here for a reason this pane has already paid for once.
 *
 * A viewport-keyed fetch misses on every ZOOM, because the key derives from the
 * viewport's size as well as its centre, so every gesture produces a request
 * whose answer arrives after the gesture has finished. ``useGraphLoader`` hit
 * exactly this and fixed it the same way: it sends ``GEO_WORLD_BOUNDS`` until
 * an answer comes back truncated, so every camera quantizes to ONE key and no
 * pan or zoom can produce a second request. Marks visibly loading in after each
 * zoom is what that change removed.
 *
 * Zones are low-cardinality -- tens per project, like alerts, not thousands --
 * so the whole set fits one answer and panning costs nothing because nothing
 * refetches. Debouncing would have made a thrashing fetch less frequent; not
 * fetching makes it correct.
 *
 * ABOVE THE CAP IT FALLS BACK TO THE VIEWPORT and says so. ``truncated`` is the
 * only signal that the world answer was incomplete, and drawing a silent subset
 * of a project's fences is the one wrong answer this layer can give: a zone that
 * exists and is not drawn reads as "there is no fence here".
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { defineSourceText } from "@/lib/i18n";

import { GEO_WORLD_BOUNDS } from "../networkViewportTiles";
import {
  MAX_GEO_STRUCTURES,
  fetchGeoShapeTypes,
  fetchGeoStructures,
  type GeoStructure,
} from "./geoZonesApi";
import { undrawableZoneCount } from "./geoZoneLayer";

/** Which types to draw is the ontology's decision, not this hook's: a null
 *  filter asks the server for every type bound to a shape that has not opted
 *  out (``geo_binding.draw_shape``), plus the fences and routes it always
 *  drew. A weather warning, a county, or a supplier footprint declared in
 *  the schema reaches the map without a client change. */
const ZONE_ENTITY_TYPES: string[] | null = null;
const WORLD_BBOX: [number, number, number, number] = [
  GEO_WORLD_BOUNDS.minX,
  GEO_WORLD_BOUNDS.minY,
  GEO_WORLD_BOUNDS.maxX,
  GEO_WORLD_BOUNDS.maxY,
];

/** The zones a pane focused on ``entityTypes`` should draw.
 *
 *  EMPTY means every type, the same reading the node half gives it, so the
 *  unfocused map is unchanged. Exported as a plain function because that is
 *  the shape this directory tests: the hook around it is a fetch and a memo.
 */
export function zonesForEntityTypes(
  structures: readonly GeoStructure[],
  entityTypes: readonly string[] | null | undefined,
): GeoStructure[] {
  if (!entityTypes || entityTypes.length === 0) return structures as GeoStructure[];
  const admitted = new Set(entityTypes);
  return structures.filter((structure) => admitted.has(structure.entity_type));
}

export interface UseGeoZonesArgs {
  projectId: string;
  /** Off until the pane has a geographic artifact, for the reason the tracks
   *  and the 3D set are: a pane drawing nothing should not spend a request. */
  enabled: boolean;
  /** The pane's active entity type filter, EMPTY meaning every type, exactly
   *  as the node half reads it.
   *
   *  Applied to the fetched answer rather than to the request on purpose. The
   *  request stays keyed on the project alone, so focusing a layer cannot
   *  reintroduce the per-gesture refetch this hook's header exists to prevent,
   *  and switching layers costs nothing because the world answer is already in
   *  hand. Narrowing only the nodes was the bug: focusing Weather left every
   *  cable and country polygon on the map, and 28 weather points underneath
   *  them read as "weather is not on the map". */
  entityTypes?: readonly string[];
  /** Bump to refetch. Without it the zone answer is fixed for the life of the
   *  pane: the key is the project, so nothing a session does re-reads it, and
   *  a shape that arrives after the pane mounted never appears. Weather alerts
   *  gaining geometry was invisible to an open tab for exactly this reason,
   *  and "reload the page" is not an answer for a live operating picture. The
   *  same live and binding revisions the tracks and marks already refresh on
   *  drive it, so the whole map refreshes on one signal rather than each layer
   *  inventing its own. */
  refreshToken?: number;
}

export interface GeoZonesState {
  structures: GeoStructure[] | null;
  /** Set when something in the answer cannot be drawn. One sentence, because
   *  an operator needs to know the map is incomplete rather than which of
   *  two reasons. */
  notice: string | null;
}

const EMPTY: GeoZonesState = { structures: null, notice: null };

export function useGeoZones({
  projectId,
  enabled,
  entityTypes,
  refreshToken = 0,
}: UseGeoZonesArgs): GeoZonesState {
  const [answer, setAnswer] = useState<{
    key: string;
    projectId: string;
    structures: GeoStructure[];
    capped: boolean;
  } | null>(null);
  // THE PROJECT is the key, not the camera. A pan changes nothing here, which
  // is the entire point: the answer is one stable world-box read. There is
  // no viewport fallback for a capped answer; one existed, and swapping the
  // map between the capped world set and a viewport set on every pan read as
  // the map glitching, with a clicked route vanishing when the viewport box
  // missed it. Every server page is read; only past MAX_GEO_STRUCTURES does
  // the answer stop, and then the map says so on screen.
  const key = enabled ? `${projectId}:${refreshToken}` : "";
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    void fetchGeoStructures({
      projectId,
      bbox: WORLD_BBOX,
      entityTypes: ZONE_ENTITY_TYPES,
      signal: controller.signal,
    })
      .then((result) => {
        if (controller.signal.aborted) return;
        setAnswer({
          key,
          projectId,
          structures: result.structures,
          capped: result.truncated,
        });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        // Silent, and one of the few silences in this pane. Every other
        // absence here is a statement about the DATA that an operator can act
        // on; a failed structures read is context the map does not have, and
        // the map without it is the map that shipped before zones existed.
        setAnswer({ key, projectId, structures: [], capped: false });
      });
    return () => controller.abort();
  }, [key, projectId]);
  // A refresh keeps the shapes on screen until the new answer lands. Showing
  // nothing in between flipped the whole map to bare points for a second on
  // every live tick. Only a different project (or a disabled pane) clears it.
  const active = key && answer?.projectId === projectId ? answer : null;
  // Joined, not the array itself: the filter arrives as a fresh array on most
  // renders and identity alone would rebuild the list for no change.
  const typeKey = (entityTypes ?? []).join("\u0000");
  return useMemo<GeoZonesState>(() => {
    if (!active) return EMPTY;
    const structures = zonesForEntityTypes(
      active.structures,
      typeKey ? typeKey.split("\u0000") : null,
    );
    // Counted on the FILTERED set so the notice can never describe a zone the
    // operator is not being shown.
    const undrawable = undrawableZoneCount(structures);
    const notices: string[] = [];
    if (active.capped) {
      notices.push(
        defineSourceText(
          "This project has more shapes than the map draws at once. The first {count, number} are shown.",
          { count: MAX_GEO_STRUCTURES },
        ),
      );
    }
    if (undrawable > 0) {
      notices.push(
        defineSourceText(
          "{count, plural, one {# zone in view is not a closed area, so it is not drawn.} other {# zones in view are not closed areas, so they are not drawn.}}",
          { count: undrawable },
        ),
      );
    }
    const notice = notices.length > 0 ? notices.join(" ") : null;
    // Every structure goes to the layer, which drops what it cannot draw. The
    // count above comes from the same function the layer uses, so the notice
    // can never disagree with what is on screen.
    return { structures, notice };
  }, [active, typeKey]);
}

/** The types this project draws as shapes, or null while the answer is
 *  pending or after it failed. Null holds nothing: a map that cannot say which
 *  dots stand for shapes draws every dot rather than risk a blank map.
 *
 *  Keyed on the project alone and read once, beside the graph. A binding
 *  change that adds a shape type after the first paint has nothing to hold,
 *  since the hold covers only a project's first shapes. */
export function useGeoShapeTypes({
  projectId,
  enabled,
}: {
  projectId: string;
  enabled: boolean;
}): ReadonlySet<string> | null {
  const [answer, setAnswer] = useState<{
    projectId: string;
    types: ReadonlySet<string>;
  } | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void fetchGeoShapeTypes({ projectId, signal: controller.signal })
      .then((types) => {
        if (!controller.signal.aborted) setAnswer({ projectId, types: new Set(types) });
      })
      .catch(() => {
        // Left unknown, which holds nothing: the dots draw as they did before
        // the hold existed, and the shapes still replace them on arrival.
        if (!controller.signal.aborted) setAnswer(null);
      });
    return () => controller.abort();
  }, [enabled, projectId]);
  return enabled && answer?.projectId === projectId ? answer.types : null;
}

/** Whether shaped types' dots are still held for the project's first shapes.
 *
 *  On from the moment zones are enabled until the canvas reports the first
 *  answer handed to MapLibre (``release``). A refresh never re-holds, because
 *  ``useGeoZones`` keeps the previous shapes until the new ones land; a new
 *  project answers null again and holds again. */
export function useGeoShapeHold({
  enabled,
  structures,
}: {
  enabled: boolean;
  structures: readonly GeoStructure[] | null;
}): { holding: boolean; release: () => void } {
  const [released, setReleased] = useState(false);
  // Reset during render, not in an effect, so not one frame of a new
  // project's dots is drawn unheld.
  if (released && enabled && structures === null) setReleased(false);
  const release = useCallback(() => setReleased(true), []);
  return { holding: enabled && !released, release };
}

