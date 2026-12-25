/**
 * The ``.ggraph`` file: a laid-out graph as one little-endian binary blob.
 *
 * Built so a browser can go from bytes to GPU buffers without parsing: every
 * column is a typed-array view straight onto the file's ArrayBuffer, aligned to
 * four bytes. A million-node graph decodes in a few milliseconds because
 * decoding allocates nothing but the views.
 *
 * Layout:
 *
 *   magic "GGRF" | u32 version | u32 nodeCount | u32 edgeCount | u32 flags
 *   u32  ids[n]
 *   f32  positions[2n]        x, y
 *   u32  lodRank[n]           0 is the most important node
 *   f32  radii[n]             if flags & RADII
 *   u8   colors[4n]           if flags & COLORS, RGBA
 *   u16  categories[n]        if flags & CATEGORIES (padded to 4 bytes)
 *   u32  edges[2m]            source, target node indices
 *   u32  labelOffsets[n + 1]  if flags & LABELS, byte offsets into labelBytes
 *   u8   labelBytes[...]      UTF-8, an empty label means "no label"
 */

import type { StaticGraph } from "./streaming/source.ts";

const MAGIC = 0x46524747; // "GGRF" read as a little-endian u32
export const GGRAPH_VERSION = 1;

const FLAG_RADII = 1;
const FLAG_COLORS = 2;
const FLAG_CATEGORIES = 4;
const FLAG_LABELS = 8;
const HEADER_BYTES = 20;

function align4(value: number): number {
  // Arithmetic, not bit masks: a column of 2 GiB or more would overflow a
  // 32-bit mask and wrap the offset negative.
  return Math.ceil(value / 4) * 4;
}

export interface EncodableGraph extends Omit<StaticGraph, "labelAt"> {
  labels?: ReadonlyArray<string | null>;
}

export function encodeGraph(graph: EncodableGraph): Uint8Array {
  const n = graph.nodeCount;
  const m = graph.edgeCount;
  assertLength("ids", graph.ids.length, n);
  assertLength("positions", graph.positions.length, n * 2);
  assertLength("lodRank", graph.lodRank.length, n);
  assertLength("edges", graph.edges.length, m * 2);
  if (graph.radii) assertLength("radii", graph.radii.length, n);
  if (graph.colors) assertLength("colors", graph.colors.length, n * 4);
  if (graph.categories) assertLength("categories", graph.categories.length, n);
  if (graph.labels) assertLength("labels", graph.labels.length, n);

  const encoder = new TextEncoder();
  const encodedLabels = graph.labels?.map((label) =>
    encoder.encode(label ?? ""),
  );
  const labelByteCount =
    encodedLabels?.reduce((total, bytes) => total + bytes.length, 0) ?? 0;

  let flags = 0;
  let size = HEADER_BYTES + n * 4 + n * 8 + n * 4;
  if (graph.radii) {
    flags |= FLAG_RADII;
    size += n * 4;
  }
  if (graph.colors) {
    flags |= FLAG_COLORS;
    size += n * 4;
  }
  if (graph.categories) {
    flags |= FLAG_CATEGORIES;
    size += align4(n * 2);
  }
  size += m * 8;
  if (encodedLabels) {
    flags |= FLAG_LABELS;
    size += (n + 1) * 4 + align4(labelByteCount);
  }

  const buffer = new ArrayBuffer(size);
  const header = new DataView(buffer);
  header.setUint32(0, MAGIC, true);
  header.setUint32(4, GGRAPH_VERSION, true);
  header.setUint32(8, n, true);
  header.setUint32(12, m, true);
  header.setUint32(16, flags, true);
  let offset = HEADER_BYTES;
  // Each column is written straight into its typed view on the output, one
  // copy whether the input is a typed array or a plain one.
  const column = <T extends TypedColumn>(Column: ColumnConstructor<T>, length: number): T => {
    const view = new Column(buffer, offset, length);
    offset += align4(view.byteLength);
    return view;
  };
  column(Uint32Array, n).set(graph.ids);
  column(Float32Array, n * 2).set(graph.positions);
  column(Uint32Array, n).set(graph.lodRank);
  if (graph.radii) column(Float32Array, n).set(graph.radii);
  if (graph.colors) column(Uint8Array, n * 4).set(graph.colors);
  if (graph.categories) column(Uint16Array, n).set(graph.categories);
  column(Uint32Array, m * 2).set(graph.edges);
  if (encodedLabels) {
    const offsets = column(Uint32Array, n + 1);
    for (let index = 0; index < n; index += 1) {
      offsets[index + 1] = offsets[index] + encodedLabels[index].length;
    }
    const bytes = column(Uint8Array, labelByteCount);
    let cursor = 0;
    for (const label of encodedLabels) {
      bytes.set(label, cursor);
      cursor += label.length;
    }
  }
  return new Uint8Array(buffer);
}

type TypedColumn = Uint8Array | Uint8ClampedArray | Uint16Array | Uint32Array | Float32Array;

interface ColumnConstructor<T extends TypedColumn> {
  new (buffer: ArrayBufferLike, byteOffset: number, length: number): T;
  readonly BYTES_PER_ELEMENT: number;
}

function assertLength(name: string, actual: number, expected: number): void {
  if (actual !== expected) {
    throw new RangeError(
      `${name} has ${actual} values, expected ${expected}.`,
    );
  }
}

/** Decode a ``.ggraph`` buffer into views over it. Throws on a malformed or
 *  truncated file rather than returning a partial graph. */
export function decodeGraph(source: ArrayBuffer | Uint8Array): StaticGraph {
  const bytes =
    source instanceof Uint8Array ? source : new Uint8Array(source);
  // Typed-array views need 4-byte alignment; copy once if the caller handed
  // over a misaligned slice.
  const aligned =
    bytes.byteOffset % 4 === 0 ? bytes : new Uint8Array(bytes);
  const buffer = aligned.buffer;
  const base = aligned.byteOffset;
  const end = base + aligned.byteLength;
  if (aligned.byteLength < HEADER_BYTES) {
    throw new RangeError("Not a .ggraph file: shorter than its header.");
  }
  const header = new DataView(buffer, base, HEADER_BYTES);
  if (header.getUint32(0, true) !== MAGIC) {
    throw new RangeError("Not a .ggraph file: bad magic number.");
  }
  const version = header.getUint32(4, true);
  if (version !== GGRAPH_VERSION) {
    throw new RangeError(`Unsupported .ggraph version ${version}.`);
  }
  const n = header.getUint32(8, true);
  const m = header.getUint32(12, true);
  const flags = header.getUint32(16, true);
  let offset = base + HEADER_BYTES;
  const take = <T extends TypedColumn>(Column: ColumnConstructor<T>, length: number): T => {
    const byteLength = length * Column.BYTES_PER_ELEMENT;
    if (offset + byteLength > end) {
      throw new RangeError(".ggraph file is truncated.");
    }
    const view = new Column(buffer, offset, length);
    offset += align4(byteLength);
    return view;
  };

  const ids = take(Uint32Array, n);
  const positions = take(Float32Array, n * 2);
  const lodRank = take(Uint32Array, n);
  const radii = flags & FLAG_RADII ? take(Float32Array, n) : undefined;
  const colors = flags & FLAG_COLORS ? take(Uint8ClampedArray, n * 4) : undefined;
  const categories = flags & FLAG_CATEGORIES ? take(Uint16Array, n) : undefined;
  const edges = take(Uint32Array, m * 2);
  for (let index = 0; index < edges.length; index += 1) {
    if (edges[index] >= n) {
      throw new RangeError(
        `.ggraph edge endpoint ${edges[index]} is outside ${n} nodes.`,
      );
    }
  }
  let labelAt: StaticGraph["labelAt"];
  if (flags & FLAG_LABELS) {
    const labelOffsets = take(Uint32Array, n + 1);
    for (let index = 0; index < n; index += 1) {
      if (labelOffsets[index] > labelOffsets[index + 1]) {
        throw new RangeError(`.ggraph label offsets decrease at node ${index}.`);
      }
    }
    const labelBytes = take(Uint8Array, labelOffsets[n]);
    const decoder = new TextDecoder();
    labelAt = (index: number) => {
      const start = labelOffsets[index];
      const stop = labelOffsets[index + 1];
      if (stop <= start) return null;
      return decoder.decode(labelBytes.subarray(start, stop));
    };
  }
  return {
    nodeCount: n,
    ids,
    positions,
    lodRank,
    radii,
    colors,
    categories,
    labelAt,
    edgeCount: m,
    edges,
  };
}
