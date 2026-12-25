/**
 * What the embedded map is showing, as an app may see it.
 *
 * An app can already MOUNT a map (``EmbeddedNetworkPane``) and drive it with
 * commands, but nothing told it what the operator then did: which entity is
 * selected, where the replay clock is, how big the answer on screen is. A
 * charts panel beside the map is unbuildable without that, because every
 * chart is a question about the thing the map is currently showing.
 *
 * This is a DERIVED, BOUNDED view of the pane handle's state rather than the
 * state itself. The pane's own state carries whole search-result rows,
 * highlighted path arrays and drawn geometry, none of which a chart needs and
 * all of which would grow without limit across a postMessage boundary that
 * fires on every pan. What survives is the vocabulary a chart asks in:
 * a selection, a clock, a count, a filter summary.
 */

/** Entity ids in the filter summary. A centred neighbourhood can name many;
 *  past this the summary says how many rather than which, because the app
 *  asked for a chart, not for the filter's contents. */
const MAX_SUMMARY_IDS = 50;

export interface EmbeddedNetworkPaneState {
  /** The entity the operator has selected, or null. */
  selectedEntityId: string | null;
  /** Nodes and edges the pane currently holds, after its filters. */
  nodeCount: number;
  edgeCount: number;
  /** Entities in the project before filtering, when the pane knows it. */
  totalEntities: number | null;
  /** Nodes the pane is hiding (filters, mention floor, the replay clock). */
  hiddenNodeCount: number;
  /** True while the pane is fetching; a chart should not read a half graph
   *  as a fallen count. */
  loading: boolean;
  /** The replay clock. ``playheadEpochSeconds`` is null in "All time", which
   *  is the pane saying the question has no instant rather than an instant of
   *  zero. */
  temporal: {
    startEpochSeconds: number;
    endEpochSeconds: number;
    playheadEpochSeconds: number;
    rate: number;
  } | null;
  /** Which entity types the pane is filtered to, and what it is centred on. */
  entityTypes: string[];
  centerEntityIds: string[];
  /** Map mode ("points" | "clusters" | "heat" | "regions"), when geographic. */
  mapMode: string | null;
  /** The region layer's level and keyed type, when in regions mode. */
  regionLevel: string | null;
}

const asString = (value: unknown): string | null =>
  typeof value === "string" && value.length > 0 ? value : null;

const asFiniteNumber = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : null;

const asCount = (value: unknown): number => {
  const count = asFiniteNumber(value);
  return count === null || count < 0 ? 0 : Math.floor(count);
};

const asStringList = (value: unknown): string[] => {
  if (!Array.isArray(value)) return [];
  const names: string[] = [];
  for (const entry of value) {
    const name = asString(entry);
    if (name !== null) names.push(name);
    if (names.length >= MAX_SUMMARY_IDS) break;
  }
  return names;
};

function temporalOf(value: unknown): EmbeddedNetworkPaneState["temporal"] {
  if (!value || typeof value !== "object") return null;
  const source = value as Record<string, unknown>;
  const start = asFiniteNumber(source.startEpochSeconds);
  const end = asFiniteNumber(source.endEpochSeconds);
  const playhead = asFiniteNumber(source.playheadEpochSeconds);
  const rate = asFiniteNumber(source.rate);
  if (start === null || end === null || playhead === null) return null;
  return {
    startEpochSeconds: start,
    endEpochSeconds: end,
    playheadEpochSeconds: playhead,
    rate: rate ?? 1,
  };
}

/** The app-visible state a pane handle's raw state describes. */
export function embeddedNetworkStateFrom(
  raw: Record<string, unknown> | null | undefined,
): EmbeddedNetworkPaneState {
  const source = raw ?? {};
  const filters = (source.filters ?? {}) as Record<string, unknown>;
  const center = source.geo_center_entity_id ?? filters.center_entity_id;
  return {
    selectedEntityId: asString(source.selected_node_id),
    nodeCount: asCount(source.node_count),
    edgeCount: asCount(source.edge_count),
    totalEntities: asFiniteNumber(source.total_entities),
    hiddenNodeCount: asCount(source.hidden_node_count),
    loading: source.loading === true,
    temporal: temporalOf(source.geo_temporal),
    entityTypes: asStringList(filters.entity_types),
    centerEntityIds: Array.isArray(center)
      ? asStringList(center)
      : asStringList([center]),
    mapMode: asString(source.geo_map_mode),
    regionLevel: asString(source.geo_region_level),
  };
}

/** Whether two states say the same thing, so an idle map stays silent.
 *
 * Structural rather than referential: the pane rebuilds its state object on
 * every read, so a reference check would post on every tick and a charts
 * panel would rerender five times a second while nothing moved. */
export function embeddedNetworkStateEquals(
  left: EmbeddedNetworkPaneState,
  right: EmbeddedNetworkPaneState,
): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

/** The same state, re-checked on arrival from the frame.
 *
 * The frame derives this shape (bounded, small) and the host re-checks it
 * rather than re-deriving: sending the pane's whole raw state on every pan
 * is what the bounding above exists to avoid, but the shape an app receives
 * is still defined here, on this side of the message boundary, so a frame
 * cannot widen it.
 */
export function parseEmbeddedNetworkState(
  value: unknown,
): EmbeddedNetworkPaneState | null {
  if (!value || typeof value !== "object") return null;
  const source = value as Record<string, unknown>;
  const center = source.centerEntityIds;
  return {
    selectedEntityId: asString(source.selectedEntityId),
    nodeCount: asCount(source.nodeCount),
    edgeCount: asCount(source.edgeCount),
    totalEntities: asFiniteNumber(source.totalEntities),
    hiddenNodeCount: asCount(source.hiddenNodeCount),
    loading: source.loading === true,
    temporal: temporalOf(source.temporal),
    entityTypes: asStringList(source.entityTypes),
    centerEntityIds: asStringList(Array.isArray(center) ? center : [center]),
    mapMode: asString(source.mapMode),
    regionLevel: asString(source.regionLevel),
  };
}

/**
 * Watch a pane's state and report it when it changes.
 *
 * The pane handle is a PULL interface with no change event -- the workspace
 * snapshot reads it the same way -- so this polls and compares. Separated
 * from the component because the interesting behaviour is the emit policy,
 * and that is worth testing without standing up a map.
 *
 * Returns a stop function.
 */
export function watchEmbeddedNetworkState(
  readState: () => Record<string, unknown> | null,
  emit: (state: EmbeddedNetworkPaneState) => void,
  intervalMs: number,
): () => void {
  let previous: EmbeddedNetworkPaneState | null = null;
  const publish = () => {
    let raw: Record<string, unknown> | null;
    try {
      raw = readState();
    } catch {
      // A pane mid-teardown throws from getState; the next tick reads a live
      // one, and a dropped sample leaves a chart one tick stale.
      return;
    }
    if (raw === null) return;
    const next = embeddedNetworkStateFrom(raw);
    if (previous && embeddedNetworkStateEquals(previous, next)) return;
    previous = next;
    emit(next);
  };
  publish();
  const timer = setInterval(publish, intervalMs);
  return () => clearInterval(timer);
}
