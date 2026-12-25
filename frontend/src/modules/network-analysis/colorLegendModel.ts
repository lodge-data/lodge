/**
 * The legend, derived from the same artifact and the same resolver the canvas
 * draws from.
 *
 * Two shapes, because the two kinds of encoding answer different questions. A
 * categorical property has members, so its key is a list of swatches with
 * counts. A numeric one has a magnitude, so its key is the ramp itself with
 * its domain labelled: a list of 900 swatches would be a wall, and rounding it
 * into buckets would invent boundaries the data does not have.
 */

import { cssColor, NO_VALUE_COLOR, rampCssGradient } from "@lodge-labs/gpu-graph";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import { buildNodeColorSource, entityTypeColorAt, paletteColorAt } from "./nodeColorSource";
import type { ColorPropertyOption, ColorSelection } from "./types";
import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

/** The full value list renders and SCROLLS — a 29-district property shows all
 *  29 districts, not 12 plus a "+17 more" apology. The cap that remains is a
 *  DOM guard for pathological cardinality (thousands of distinct values,
 *  where the repeating palette long since stopped keying anything): those
 *  overflow into the "+N more" line instead of freezing the pane. */
export const MAX_LEGEND_ROWS = 200;

/** The key of an entity type's row in a type-coloured legend. */
export function entityTypeRowKey(entityType: string): string {
  return `type-${entityType}`;
}

export interface ColorLegendRow {
  key: string;
  label: LocalizedText;
  color: string;
  count: number | null;
}

export type ColorLegendModel =
  | {
      kind: "categorical";
      rows: ColorLegendRow[];
      hiddenCount: number;
      /** Nodes with no value for the chosen property. ``null`` for entity type
       *  and cluster, where every node has one by construction. */
      noValueCount: number | null;
    }
  | {
      kind: "numeric";
      min: number;
      max: number;
      gradient: string;
      noValueCount: number;
    }
  | {
      /** Nothing to key: the selection resolves to no values at all. The
       *  message says which of the several reasons applies. */
      kind: "empty";
      message: LocalizedText;
    };

export const NO_VALUE_SWATCH = cssColor(NO_VALUE_COLOR);

export interface ColorLegendArgs {
  selection: ColorSelection;
  graph: PackedNetworkBinaryGraph | null;
  /** Entity type names in the SAME order the renderer assigns palette indices.
   *  The artifact's own table when there is one; the fallback exists for the
   *  JSON graph path, which has no packed type table. */
  entityTypes: readonly string[];
  entityTypeColors?: ReadonlyMap<string, string>;
  typeCounts?: Record<string, number> | null;
  communityCount?: number | null;
  /** The capability entry for a property selection, for its display label and
   *  for the reason the server gave when it refused to pack it. */
  option?: ColorPropertyOption | null;
  /** Whether an artifact is in flight. It is the difference between "the
   *  property is on its way" and "this view cannot carry it", which are two
   *  different things to tell an operator staring at entity-type colours. */
  loading?: boolean;
}

export function buildColorLegendModel({
  selection,
  graph,
  entityTypes,
  entityTypeColors,
  typeCounts,
  communityCount,
  option,
  loading = false,
}: ColorLegendArgs): ColorLegendModel {
  if (selection.kind === "community") {
    const observed = graph
      ? Array.from(new Set(Array.from(graph.arrays.nodeCommunity))).sort(
          (a, b) => a - b,
        )
      : [];
    const labels = observed.length > 0
      ? observed
      : Array.from({ length: communityCount ?? 0 }, (_, i) => i);
    const total = labels.length;
    if (total <= 0) {
      return {
        kind: "empty",
        message: defineSourceText(
          "No clusters were detected in this projection.",
        ),
      };
    }
    return {
      kind: "categorical",
      rows: Array.from(
        { length: Math.min(total, MAX_LEGEND_ROWS) },
        (_, i) => ({
          key: `community-${labels[i]}`,
          label: defineSourceText("Cluster {value0}", { value0: labels[i] }),
          color: cssColor(paletteColorAt(i)),
          count: null,
        }),
      ),
      hiddenCount: Math.max(0, total - MAX_LEGEND_ROWS),
      noValueCount: null,
    };
  }

  if (selection.kind === "entity_type") {
    if (entityTypes.length === 0) {
      return {
        kind: "empty",
        message: defineSourceText("No entities are drawn in this view."),
      };
    }
    return {
      kind: "categorical",
      // Order matters: the renderer assigns palette index by position in this
      // array, so the legend must not sort it.
      rows: entityTypes.slice(0, MAX_LEGEND_ROWS).map((name, index) => ({
        key: entityTypeRowKey(name),
        label: name.replace(/_/g, " "),
        color: cssColor(entityTypeColorAt(name, index, entityTypeColors)),
        count: typeCounts?.[name] ?? null,
      })),
      hiddenCount: Math.max(0, entityTypes.length - MAX_LEGEND_ROWS),
      noValueCount: null,
    };
  }

  if (selection.kind === "object_state") {
    // The rows come from the state sidecar, which the geographic pane owns,
    // so they are supplied rather than derived here: this module has the
    // artifact and the artifact has never heard of a state. An empty legend
    // means the sidecar has not answered yet or nothing in view has a state,
    // and the pane says which -- silence here would read as "nothing has a
    // state", which is a claim.
    return {
      kind: "empty",
      message: defineSourceText("Operational state is drawn by the map pane."),
    };
  }

  const label = option?.label ?? selection.key.replace(/_/g, " ");
  if (option && !option.colorable) {
    return {
      kind: "empty",
      message:
        option.reason ??
        defineSourceText("{value0} cannot be coloured by.", { value0: label }),
    };
  }

  // Which table the CANVAS resolved, from the same builder the canvas draws
  // with. Reading ``graph.colorProperty`` here instead would be a second
  // decision about whether the artifact carries the property, and the legend's
  // whole job is to state the first one.
  const source = graph ? buildNodeColorSource(graph, selection) : null;
  const packed = source?.packed ?? null;
  if (!source || source.degraded === "pending" || !packed) {
    return {
      kind: "empty",
      message: loading
        ? defineSourceText(
            "Loading {value0}. Nodes stay coloured by entity type until it arrives.",
            { value0: label },
          )
        : defineSourceText(
            "{value0} is not in this view's artifact, so nodes stay coloured by entity type.",
            { value0: label },
          ),
    };
  }

  if (packed.kind === "numeric") {
    if (packed.min === null || packed.max === null) {
      return {
        kind: "empty",
        message: defineSourceText(
          "No entity in this view has a value for {value0}.",
          { value0: label },
        ),
      };
    }
    return {
      kind: "numeric",
      min: packed.min,
      max: packed.max,
      gradient: rampCssGradient(),
      noValueCount: packed.nullCount,
    };
  }

  if (packed.values.length === 0) {
    return {
      kind: "empty",
      message: defineSourceText(
        "No entity in this view has a value for {value0}.",
        {
          value0: label,
        },
      ),
    };
  }
  return {
    kind: "categorical",
    rows: packed.values.slice(0, MAX_LEGEND_ROWS).map((value, index) => ({
      key: `prop-${value}`,
      label: value,
      color: cssColor(paletteColorAt(index)),
      count: packed.counts[index] ?? 0,
    })),
    // Unshown named rows plus the hashed-overflow values the dictionary
    // never named: both are real colours on the canvas the key is not
    // itemizing, and the "+N more" line owes the reader the full number.
    hiddenCount:
      Math.max(0, packed.values.length - MAX_LEGEND_ROWS) +
      packed.overflowValueCount,
    noValueCount: packed.nullCount,
  };
}
