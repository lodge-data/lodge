/**
 * One applied property filter, keyed by property name. Shape and wire
 * serialization live in ``@/lib/propertyFilterParams`` (shared with the
 * workspace entity filters); re-exported here so network callers keep a
 * single import site for graph types.
 */
import type { PropertyFilterValue } from "@/lib/propertyFilterParams";
export type { PropertyFilterValue } from "@/lib/propertyFilterParams";

export * from "./graph-types";
export * from "./entity-types";

export interface SearchResult {
  id: string;
  canonical_name: string;
  entity_type: string;
  mention_count: number;
}

export type GraphLayer = "world" | "operational" | "all";

export interface NetworkFilters {
  layer?: GraphLayer;
  entity_types: string[];
  relationship_types: string[];
  min_mention_count: number;
  // Always a concrete visual window size. Large projections remain queryable
  // through search/focus/viewport windows; the browser render path must stay
  // bounded.
  max_nodes: number;
  /** Scope to entities within ``hops`` of ANY of these centers; empty
   * means unscoped. Multiple centers union their neighbourhoods. */
  center_entity_ids: readonly string[];
  hops: number;
  property_filters?: Record<string, PropertyFilterValue>;
}

/**
 * Workspace data source discriminator.
 *
 * "entities" — default; loads from /network/graph using document entities.
 * "mapping" — loads from a NetworkMapping (user-uploaded data). `kind`
 *             selects live draft (/network/mappings/{id}/graph) vs a
 *             published snapshot (/publications/{id}).
 */
export type NetworkSource =
  | { source: "entities" }
  | {
      source: "mapping";
      mapping_id: string;
      kind?: "live" | "publication";
    };

/** Facet catalog returned by /network/mappings/{id}/facets. */
export type MappingFacetSpec =
  | { type: "multi"; values: (string | number | null)[] }
  | { type: "range"; min: number | null; max: number | null }
  | { type: "daterange"; min: string | null; max: string | null };

export type MappingFacets = Record<string, MappingFacetSpec>;

/**
 * Filter state for a mapping-sourced workspace. Keyed by column name;
 * the value shape is determined by the filter's catalog type.
 */
export type MappingFilterValue =
  | string[]
  | { min: number | null; max: number | null }
  | { min: string | null; max: string | null };

export type MappingFilters = Record<string, MappingFilterValue>;

/**
 * Entry in a NetworkMapping.filters catalog. Mirrors the stored JSON
 * shape from backend/models/network_mapping.py.
 */
export interface MappingFilterSpec {
  col: string;
  type: "multi" | "range" | "daterange";
  display_name?: string | null;
}

/**
 * Minimal subset of NetworkMapping needed by the frontend for
 * dynamic rendering.
 */
export interface MappingConfig {
  id?: string;
  display_name: string;
  node_id_col: string;
  node_label_col: string | null;
  edge_source_col: string;
  edge_target_col: string;
  edge_weight_col: string | null;
  color_by_col: string | null;
  size_by_col: string | null;
  shape_by_col: string | null;
  filters: MappingFilterSpec[];
}

/**
 * Graph response shape from /network/mappings/{id}/graph. Node+edge
 * rows carry the raw DataTable columns under the node's id/label, so
 * downstream color/size helpers can read color_by_col etc.
 */
export interface MappingGraphNode {
  id: string | number;
  label?: string | number | null;
  [key: string]: unknown;
}

export interface MappingGraphEdge {
  source: string | number;
  target: string | number;
  weight?: number | null;
}

export interface MappingGraphResponse {
  nodes: MappingGraphNode[];
  edges: MappingGraphEdge[];
  stats: {
    node_count: number;
    edge_count: number;
    truncated: boolean;
    row_cap: number;
  };
}

export interface NeighborCounts {
  relationship_types: Record<string, number>;
  total: number;
}

/** Typed facet spec from /network/property-facets (sidecar-table backed).
 *  pending marks a "multi" facet whose value counts timed out server-side
 *  (key/kind are still known; values stays empty until a retry succeeds). */
export type PropertyFacetSpec =
  | { key: string; kind: "multi"; values: { value: string; count: number }[]; pending?: boolean }
  | { key: string; kind: "range"; min: number | null; max: number | null }
  | { key: string; kind: "daterange"; min: string | null; max: string | null };

export interface PropertyFacets {
  facets: PropertyFacetSpec[];
  /** True when the aggregate query timed out server-side: render a
   *  still-computing state rather than trusting an empty/partial vocabulary. */
  partial?: boolean;
}

/** A packed per-node graph metric that can drive node size. */
export type NodeMetric = "degree" | "pagerank" | "betweenness" | "mention_count";
/** What a pane sizes its nodes by. ``uniform`` draws every node at one size
 *  and is the default: sizing by a metric is an explicit operator choice
 *  ("Size by connections" is ``degree``). The persisted and command spelling
 *  is ``node_size``; see ``nodeSize.ts``. */
export type SizeMetric = "uniform" | NodeMetric;
export const DEFAULT_SIZE_METRIC: SizeMetric = "uniform";
/** The two colourings every artifact can serve without asking for anything:
 *  they read ``node_entity_type_code`` and ``node_community``, which are packed
 *  unconditionally. Kept as its own type because the default request path must
 *  stay byte-identical — see ``ColorSelection``. */
export type ColorMode = "entity_type" | "community";
export type ShapeMode = "none" | "entity_type";

/**
 * What a pane colours its nodes by.
 *
 * ``entity_type`` and ``community`` cost nothing: the arrays are already in
 * every artifact. A ``property`` selection is a different artifact — the server
 * packs one extra node array for it — so it is a request parameter and part of
 * the artifact's identity, not a client-side restyle.
 *
 * ``object_state`` is a THIRD shape, and it is neither of those. It costs no
 * change to the artifact — the states arrive from their own sidecar, because
 * state moves on operational tempo while the artifact is cached by viewport —
 * so it must not reach ``colorPropertyKey`` and change what is requested. But
 * it is also not always drawable: an artifact whose entities have no states
 * yet colours nothing, which the legend says rather than falling back silently.
 */
export type ColorSelection =
  | { kind: "entity_type" }
  | { kind: "community" }
  | { kind: "object_state" }
  | { kind: "property"; key: string };

export const COLOR_SELECTION_ENTITY_TYPE: ColorSelection = {
  kind: "entity_type",
};

/** The property key a selection asks the server to pack, or ``null`` when the
 *  selection needs no extra array. This is the single definition of "does this
 *  selection change the artifact", used by the request builders and by every
 *  cache key that has to stay honest about what it is holding. */
export function colorPropertyKey(selection: ColorSelection): string | null {
  return selection.kind === "property" ? selection.key : null;
}

/** Wire form of a selection for a ``<select>`` element and for pane snapshots.
 *  Properties are prefixed so a property literally named ``community`` cannot
 *  collide with the cluster option. */
const COLOR_SELECTION_PROPERTY_PREFIX = "property:";

export function colorSelectionValue(selection: ColorSelection): string {
  return selection.kind === "property"
    ? `${COLOR_SELECTION_PROPERTY_PREFIX}${selection.key}`
    : selection.kind;
}

export function colorSelectionFromValue(value: string): ColorSelection {
  if (value.startsWith(COLOR_SELECTION_PROPERTY_PREFIX)) {
    return {
      kind: "property",
      key: value.slice(COLOR_SELECTION_PROPERTY_PREFIX.length),
    };
  }
  if (value === "community") return { kind: "community" };
  if (value === "object_state") return { kind: "object_state" };
  return { kind: "entity_type" };
}

export function colorSelectionsEqual(
  a: ColorSelection,
  b: ColorSelection,
): boolean {
  if (a.kind !== b.kind) return false;
  return a.kind !== "property" || a.key === (b as { key: string }).key;
}

/** Legacy two-way colour mode for the consumers that only ever knew about the
 *  always-packed arrays. A property selection falls back to entity type there,
 *  which is what those artifacts can actually draw. */
export function colorModeOf(selection: ColorSelection): ColorMode {
  return selection.kind === "community" ? "community" : "entity_type";
}

/**
 * One entry from ``/network/color-properties``: a declared property and
 * whether the server is willing to pack it.
 *
 * ``colorable: false`` entries are kept rather than dropped so the dropdown can
 * say WHY a property is missing. A property silently absent from a list of
 * everything else the ontology declares reads as a bug.
 *
 * Deliberately carries no ``kind``. Whether a property is drawn as a ramp or
 * as swatches is decided by the ARTIFACT's packed table
 * (``PackedColorProperty.kind``), which is what the canvas coloured from; a
 * second kind on the capability entry would be a second authority for the
 * same question, and the legend would have no way to tell which one the pane
 * on screen obeyed.
 */
export interface ColorPropertyOption {
  key: string;
  label: string;
  colorable: boolean;
  /** Server-supplied reason, present only when ``colorable`` is false. */
  reason?: string | null;
  distinct_count?: number | null;
  min?: number | null;
  max?: number | null;
}

export interface ColorPropertiesResponse {
  properties: ColorPropertyOption[];
}

export interface LegendEntry {
  key: string;
  label: string;
  color: string;
  count: number;
}
