/**
 * One definition of "what colour is node N", shared by the scene builders and
 * by the legend.
 *
 * The legend is a claim about what the canvas drew. Deriving the two
 * independently is how a swatch ends up naming a colour no node has: the
 * palette index for a categorical property is not the palette index for an
 * entity type, and nothing but a shared resolver keeps them from drifting.
 * That is why the resolved packed table and the reason a selection was NOT
 * honoured are fields on the source rather than facts each caller re-derives
 * from ``graph.colorProperty``.
 */

import {
  GRAPH_PALETTE,
  DEFAULT_NODE_COLOR,
  NO_VALUE_COLOR,
  rampColorAt,
  rampPosition,
  parseCssColor,
} from "@lodge-labs/gpu-graph";
import type {
  PackedColorProperty,
  PackedNetworkBinaryGraph,
} from "./network-binary-format";
import type { ColorSelection } from "./types";

export type Rgba = [number, number, number, number];

/**
 * Why a pane is not colouring by what the operator asked for.
 *
 * ``pending`` is the honest state between choosing a property and the artifact
 * that carries it arriving: the pane keeps drawing entity types rather than
 * flashing every node to "no value", because the artifact on screen genuinely
 * does not know the property.
 */
export type ColorDegradation = "pending" | null;

export interface NodeColorSource {
  degraded: ColorDegradation;
  /** The packed table this source resolves against. ``null`` for entity type
   *  and cluster, which read arrays every artifact carries, and for a property
   *  the artifact has not brought yet. The legend keys its swatches off this
   *  rather than reading the artifact again. */
  packed: PackedColorProperty | null;
  /** The colour for node ``index``.
   *
   *  Returns a SHARED tuple: the palette entry, a ramp sample, or the no-value
   *  constant. Both scene builders copy the four channels straight into a
   *  ``Uint8ClampedArray``, so allocating a fresh array per node cost one
   *  allocation per node per scene build -- 200k of them on every filter,
   *  spotlight or metric change. Callers must read it, never mutate it. */
  colorAt: (index: number) => Rgba;
}

/** Palette entry for ``index``, which is a categorical code: an entity type's
 *  position, a cluster id, or a property value's dictionary code. One table,
 *  so the legend's swatch N is the colour the canvas drew for code N. */
export function paletteColorAt(index: number): Rgba {
  return (GRAPH_PALETTE[index % GRAPH_PALETTE.length] ??
    DEFAULT_NODE_COLOR) as Rgba;
}

export function isEntityTypeColor(value: unknown): value is string {
  return typeof value === "string" && /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(value);
}

export function entityTypeColorAt(
  name: string,
  index: number,
  colors?: ReadonlyMap<string, string>,
): Rgba {
  const value = colors?.get(name);
  const fallback = paletteColorAt(index);
  return isEntityTypeColor(value)
    ? parseCssColor(value, fallback)
    : fallback;
}

/**
 * The ramp, pre-sampled.
 *
 * ``rampColorAt`` interpolates and allocates a tuple per call, which at a
 * 200k-node window is 200k allocations for a scene the GPU receives as bytes
 * anyway. 256 samples is finer than the 8-bit channels the ramp is quantised
 * into on the way to the buffer, so the LUT is not an approximation of the
 * drawn colour, it IS the drawn colour.
 */
const RAMP_LUT_SIZE = 256;
const RAMP_LUT: Rgba[] = Array.from({ length: RAMP_LUT_SIZE }, (_, index) =>
  rampColorAt(index / (RAMP_LUT_SIZE - 1)),
);

/** The no-value colour as one shared tuple. Spreading it per node was the
 *  other half of the per-node allocation. */
const NO_VALUE_RGBA: Rgba = NO_VALUE_COLOR;

function rampLutColorAt(position: number): Rgba {
  if (!Number.isFinite(position)) return NO_VALUE_RGBA;
  const clamped = Math.min(1, Math.max(0, position));
  return RAMP_LUT[Math.round(clamped * (RAMP_LUT_SIZE - 1))] ?? NO_VALUE_RGBA;
}

/** The ramp colour for ``value`` against a packed numeric domain, or the
 *  no-value colour when there is no value or no domain. The one place a
 *  replay sidecar turns a value read at the playhead into the colour the
 *  legend already keys off. */
export function numericPropertyColor(
  packed: Extract<PackedColorProperty, { kind: "numeric" }>,
  value: number | null | undefined,
): Rgba {
  if (
    packed.min === null ||
    packed.max === null ||
    value === null ||
    value === undefined ||
    Number.isNaN(value)
  ) {
    return NO_VALUE_RGBA;
  }
  return rampLutColorAt(rampPosition(value, packed.min, packed.max));
}

export function buildNodeColorSource(
  graph: PackedNetworkBinaryGraph,
  selection: ColorSelection,
  entityTypeColors?: ReadonlyMap<string, string>,
): NodeColorSource {
  const arrays = graph.arrays;
  if (selection.kind === "community") {
    return {
      degraded: null,
      packed: null,
      // Communities are signed: -1 is "unassigned", and a negative modulo
      // would index off the front of the palette.
      colorAt: (index) =>
        paletteColorAt(Math.max(0, arrays.nodeCommunity[index] ?? 0)),
    };
  }

  const typeColors = (graph.entityTypes ?? []).map((name, index) =>
    entityTypeColorAt(name, index, entityTypeColors),
  );
  const entityTypeSource: NodeColorSource = {
    degraded: null,
    packed: null,
    colorAt: (index) => {
      const code = arrays.nodeEntityTypeCode[index] ?? 0;
      return typeColors[code] ?? paletteColorAt(code);
    },
  };
  if (selection.kind === "entity_type") return entityTypeSource;

  // Operational state is NOT packed and never will be: it moves on operational
  // tempo while the artifact is cached by viewport, so it arrives from its own
  // sidecar and is resolved where the node ids are decodable -- the scene, not
  // here. Falling through to the entity type means a consumer that has not
  // been taught about state still draws something truthful.
  if (selection.kind === "object_state") return entityTypeSource;

  const packed = graph.colorProperty;
  if (!packed || packed.key !== selection.key) {
    return { ...entityTypeSource, degraded: "pending" };
  }

  if (packed.kind === "numeric") {
    const { min, max } = packed;
    const values = arrays.nodeColorValue;
    return {
      degraded: null,
      packed,
      colorAt: (index) => {
        const value = values[index];
        // No domain means no node in the window carries the property, so every
        // node is the no-value colour rather than the bottom of a ramp that
        // does not exist.
        if (
          min === null ||
          max === null ||
          value === undefined ||
          Number.isNaN(value)
        ) {
          return NO_VALUE_RGBA;
        }
        return rampLutColorAt(rampPosition(value, min, max));
      },
    };
  }

  const codes = arrays.nodeColorCode;
  // Overflow bucket codes after the named dictionary are legitimate colours
  // the legend cannot name individually; anything past even those is an
  // artifact this client cannot interpret and stays the no-value colour.
  const maxCode = packed.values.length + packed.overflowBucketCount;
  return {
    degraded: null,
    packed,
    colorAt: (index) => {
      const code = codes[index] ?? 0;
      if (code === 0 || code > maxCode) return NO_VALUE_RGBA;
      return paletteColorAt(code - 1);
    },
  };
}
