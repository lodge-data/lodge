const DEFAULT_NODE_COLOR: [number, number, number, number] = [
  129, 140, 248, 255,
];
const DEFAULT_LABEL_COLOR: [number, number, number, number] = [
  255, 255, 255, 230,
];
const SELECTED_NODE_COLOR: [number, number, number, number] = [
  0, 229, 255, 255,
];
const SELECTED_LINE_COLOR: [number, number, number, number] = [
  179, 246, 255, 255,
];
const PATH_COLOR: [number, number, number, number] = [245, 158, 11, 255];
// Legacy flat-white edge colors, still used as the tint fallback when a source
// node has no resolvable color. Tinted edges (below) are the default look.
const EDGE_COLOR: [number, number, number, number] = [148, 163, 199, 46];
const DIM_EDGE_COLOR: [number, number, number, number] = [148, 163, 199, 16];
const TRANSPARENT: [number, number, number, number] = [0, 0, 0, 0];
const EDGE_WIDTH_PX = 1.35;
const PATH_EDGE_WIDTH_PX = 2;

// --- Cluster-readability + depth styling -----------------------------------
// A thin dark rim around every node separates overlapping dots in dense
// clusters (the same technique Gephi/Cosmograph exports use); without it,
// thousands of opaque same-color circles merge into an unreadable carpet.
const NODE_RIM_COLOR: [number, number, number, number] = [7, 9, 16, 215];
// Rim for dimmed (spotlighted-out) nodes: same hue, receding alpha. One
// definition so the three scene builders cannot drift apart.
const DIM_NODE_RIM_COLOR: [number, number, number, number] = [7, 9, 16, 60];
const NODE_RIM_WIDTH_PX = 1;
// Edges inherit their source node's hue at low alpha so cluster structure
// reads as colored flows instead of a white blowout at every hub.
const EDGE_TINT_ALPHA = 64;
const OVERVIEW_EDGE_TINT_ALPHA = 72;
const DIM_EDGE_TINT_ALPHA = 14;
// Soft halo drawn under the highest-ranked nodes: fill alpha for the bloom
// disc and the radius multiplier relative to the node's own radius.
// Byte form of CATEGORICAL_PALETTE from mapping-visuals. The packed renderer
// consumes the same ordered palette as RGBA bytes.
const GRAPH_PALETTE: Array<[number, number, number, number]> = [
  [99, 102, 241, 255],
  [245, 158, 11, 255],
  [16, 185, 129, 255],
  [239, 68, 68, 255],
  [139, 92, 246, 255],
  [236, 72, 153, 255],
  [20, 184, 166, 255],
  [249, 115, 22, 255],
  [59, 130, 246, 255],
  [132, 204, 22, 255],
  [6, 182, 212, 255],
  [225, 29, 72, 255],
  [168, 85, 247, 255],
  [34, 197, 94, 255],
  [234, 179, 8, 255],
];

// --- continuous ramp for numeric colour properties -------------------------
// A categorical palette cannot carry a magnitude: fifteen unrelated hues say
// "these are different", not "this one is larger". A numeric property gets a
// sequential ramp instead.
//
// The ramp runs indigo -> blue -> teal -> green -> lime -> yellow. Three
// constraints picked it:
//   - It is a blue-to-yellow progression, not a red-to-green one. Red-green is
//     the axis ~8% of male readers cannot separate, and an analyst who reads
//     "high" as "low" on a capacity map has drawn a wrong conclusion, not a
//     confusing one.
//   - Luminance rises monotonically along it, so the ordering survives even
//     when hue does not. That is what makes it readable in greyscale print and
//     under any colour-vision deficiency.
//   - Both ends stay legible on both backgrounds this ships to: a recessed
//     mid-grey map basemap and the near-black canvas of a graph view. That is why the dark end stops at a saturated indigo
//     rather than continuing down into the near-black that viridis-style ramps
//     start from, which would disappear against the graph canvas.
const SEQUENTIAL_RAMP: Array<[number, number, number, number]> = [
  [66, 99, 235, 255],
  [28, 126, 214, 255],
  [12, 166, 160, 255],
  [64, 192, 87, 255],
  [169, 227, 75, 255],
  [255, 212, 59, 255],
];

// Nodes with no value for the chosen property. Deliberately off the ramp: a
// desaturated slate is on neither the blue nor the yellow end, so an unset
// capacity cannot be misread as the bottom of the scale. It keeps full alpha
// because a translucent dot on a basemap reads as a rendering artifact rather
// than as a stated absence; the legend names it.
const NO_VALUE_COLOR: [number, number, number, number] = [107, 116, 136, 235];

export {
  SEQUENTIAL_RAMP,
  NO_VALUE_COLOR,
  DEFAULT_NODE_COLOR,
  DEFAULT_LABEL_COLOR,
  SELECTED_NODE_COLOR,
  SELECTED_LINE_COLOR,
  PATH_COLOR,
  EDGE_COLOR,
  DIM_EDGE_COLOR,
  TRANSPARENT,
  EDGE_WIDTH_PX,
  PATH_EDGE_WIDTH_PX,
  NODE_RIM_COLOR,
  DIM_NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
  EDGE_TINT_ALPHA,
  OVERVIEW_EDGE_TINT_ALPHA,
  DIM_EDGE_TINT_ALPHA,
  GRAPH_PALETTE,
};

/**
 * The ramp sampled at ``t`` in [0, 1], linearly interpolated between stops.
 * Out-of-range inputs clamp rather than wrap: a value at the domain edge is at
 * the edge of the ramp, never back at the other end.
 */
export function rampColorAt(t: number): [number, number, number, number] {
  if (!Number.isFinite(t)) return [...NO_VALUE_COLOR];
  const clamped = Math.min(1, Math.max(0, t));
  const last = SEQUENTIAL_RAMP.length - 1;
  const scaled = clamped * last;
  const lowIndex = Math.min(last, Math.floor(scaled));
  const highIndex = Math.min(last, lowIndex + 1);
  const low = SEQUENTIAL_RAMP[lowIndex] as [number, number, number, number];
  const high = SEQUENTIAL_RAMP[highIndex] as [number, number, number, number];
  const mix = scaled - lowIndex;
  return [
    Math.round(low[0] + (high[0] - low[0]) * mix),
    Math.round(low[1] + (high[1] - low[1]) * mix),
    Math.round(low[2] + (high[2] - low[2]) * mix),
    255,
  ];
}

/** CSS gradient stops for a legend's ramp bar. Built from the same array the
 *  GPU buffers are built from, so the bar cannot drift from the map.
 *
 *  Defaults to the sequential ramp, and takes one so that a layer drawing a
 *  variant of it (a density surface that rises in alpha along the same
 *  hues) gets its bar from this serializer rather than
 *  from a second copy of the stop arithmetic. Alpha is always emitted: an
 *  opaque stop is ``rgba(…, 1.000)``, which no browser distinguishes from the
 *  ``rgb()`` this used to write. */
export function rampCssGradient(
  ramp: ReadonlyArray<readonly [number, number, number, number]> = SEQUENTIAL_RAMP,
): string {
  const stops = ramp.map((color, index) => {
    const percent = (index / (ramp.length - 1)) * 100;
    return `${cssColor(color)} ${percent.toFixed(1)}%`;
  });
  return `linear-gradient(to right, ${stops.join(", ")})`;
}

/** Position of ``value`` inside ``[min, max]``. A degenerate domain (every
 *  node carrying the same number) maps to the middle of the ramp rather than
 *  to an end: neither end is true when there is no spread. */
export function rampPosition(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return Number.NaN;
  if (!(max > min)) return 0.5;
  return (value - min) / (max - min);
}

export function cssColor(color: readonly [number, number, number, number]) {
  return `rgba(${color[0]}, ${color[1]}, ${color[2]}, ${(color[3] / 255).toFixed(3)})`;
}

/** An edge color derived from its source node's fill: same hue, low alpha.
 *  Takes channel scalars so buffer-reading callers pass bytes directly
 *  without allocating a temporary color tuple per edge. */
export function edgeTint(
  r: number,
  g: number,
  b: number,
  alpha: number,
): [number, number, number, number] {
  return [r, g, b, alpha];
}

export function colorToBuffer(
  buffer: Uint8Array | Uint8ClampedArray,
  offset: number,
  color: [number, number, number, number],
) {
  buffer[offset] = color[0];
  buffer[offset + 1] = color[1];
  buffer[offset + 2] = color[2];
  buffer[offset + 3] = color[3];
}

export function dimColor(
  color: [number, number, number, number],
  alphaScale: number,
) {
  return [color[0], color[1], color[2], Math.round(color[3] * alphaScale)] as [
    number,
    number,
    number,
    number,
  ];
}

export function scaleGpuGraphPosition(
  position: [number, number],
  center: [number, number],
  scale: number,
): [number, number] {
  return [
    center[0] + (position[0] - center[0]) * scale,
    center[1] + (position[1] - center[1]) * scale,
  ];
}

export function parseCssColor(
  value: unknown,
  fallback: [number, number, number, number],
): [number, number, number, number] {
  if (typeof value !== "string" || value.length === 0) return [...fallback];
  const trimmed = value.trim();
  if (!trimmed.startsWith("#")) return [...fallback];

  const raw = trimmed.slice(1);
  if (raw.length === 3 || raw.length === 4) {
    const channels = raw
      .split("")
      .map((part) => Number.parseInt(part + part, 16));
    if (channels.some((channel) => Number.isNaN(channel))) return [...fallback];
    return [
      channels[0],
      channels[1],
      channels[2],
      channels.length === 4 ? channels[3] : 255,
    ];
  }
  if (raw.length === 6 || raw.length === 8) {
    const channels = raw
      .match(/.{2}/g)
      ?.map((part) => Number.parseInt(part, 16));
    if (!channels || channels.some((channel) => Number.isNaN(channel))) {
      return [...fallback];
    }
    return [
      channels[0],
      channels[1],
      channels[2],
      channels.length === 4 ? channels[3] : 255,
    ];
  }

  return [...fallback];
}

export function edgeKey(source: string, target: string): string {
  return `${source}\u0000${target}`;
}
