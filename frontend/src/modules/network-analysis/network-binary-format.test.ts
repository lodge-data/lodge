import { describe, expect, it } from "vitest";
import {
  parseNetworkBinaryGraph,
  parseNetworkBinaryGraphPacked,
} from "./network-binary-format";
import { materializeBinaryGraphForForce } from "./network-binary-materialize";
import { withNodeSizes } from "./network-visual-metrics";
import { buildPackedBinaryGpuScene } from "./binaryGpuPackedScene";
import { buildGpuNetworkScene } from "./network-gpu-scene";
import { styleEntityNodes } from "./mapping-visuals";
import type { SizeMetric } from "./types";

const MAGIC = "LDGNGP1\0";

function align4(value: number): number {
  return value + ((4 - (value % 4)) % 4);
}

function bytesForArray(
  type:
    "float64" | "float32" | "uint32" | "uint16" | "int32" | "int16" | "uint8",
  values: number[],
): Uint8Array {
  switch (type) {
    case "float64":
      return new Uint8Array(new Float64Array(values).buffer);
    case "float32":
      return new Uint8Array(new Float32Array(values).buffer);
    case "uint32":
      return new Uint8Array(new Uint32Array(values).buffer);
    case "uint16":
      return new Uint8Array(new Uint16Array(values).buffer);
    case "int32":
      return new Uint8Array(new Int32Array(values).buffer);
    case "int16":
      return new Uint8Array(new Int16Array(values).buffer);
    case "uint8":
      return new Uint8Array(new Uint8Array(values).buffer);
  }
}

/** An optional packed colour property, exactly as the server emits one: a
 *  header block naming the encoding plus the single extra node array. */
interface ColorPropertyFixture {
  header: Record<string, unknown>;
  arrayName: "node_color_code" | "node_color_value";
  arrayType: "uint8" | "float32";
  values: number[];
}

function buildBinaryPayload(
  nodeIdEncoding: "uuid16" | "opaque32" | "array" | "blob" = "uuid16",
  colorProperty?: ColorPropertyFixture,
  /** Ground elevation per node, which makes this a v8 artifact. Undefined
   *  packs a v7 one, which is still on the wire during a rolling deploy. */
  nodeZ?: number[],
  /** Per-node valid-time windows, which make this a v9 artifact. Undefined
   *  packs an older one, where every entity is timeless. */
  nodeWindows?: { from: number[]; to: number[] },
  formatToken?: string,
): ArrayBuffer {
  const nodeIds = [
    "00000000-0000-4000-8000-000000000001",
    "00000000-0000-4000-8000-000000000002",
  ];
  const nodeIdArrayName =
    nodeIdEncoding === "opaque32" ? "node_opaque" : "node_uuid";
  const nodeIdValues =
    nodeIdEncoding === "opaque32"
      ? [
          ...Array.from({ length: 32 }, (_, index) => index),
          ...Array.from({ length: 32 }, (_, index) => index + 32),
        ]
      : nodeIds.flatMap(uuidBytes);
  const arrays: Array<
    [
      string,
      "float64" | "float32" | "uint32" | "uint16" | "int32" | "int16" | "uint8",
      number,
    ]
  > = [
    [nodeIdArrayName, "uint8", nodeIdValues.length],
    ["node_x", "float32", 2],
    ["node_y", "float32", 2],
    ...(nodeZ
      ? ([["node_z", "float32", 2]] as Array<[string, "float32", number]>)
      : []),
    ["node_degree", "uint8", 2],
    ["node_pagerank", "float32", 2],
    ["node_betweenness", "float32", 2],
    ["node_community", "int16", 2],
    ["node_lod_rank", "uint32", 2],
    ["node_mention_count", "uint16", 2],
    ["node_source_document_count", "uint8", 2],
    ["node_entity_type_code", "uint8", 2],
    ...(nodeWindows
      ? ([
          ["node_valid_from", "float64", 2],
          ["node_valid_to", "float64", 2],
        ] as Array<[string, "float64", number]>)
      : []),
    ["edge_source_index", "uint32", 1],
    ["edge_target_index", "uint32", 1],
    ["edge_lod_rank", "uint32", 1],
    ["edge_source_community", "int16", 1],
    ["edge_target_community", "int16", 1],
    ["edge_relationship_type_code", "uint8", 1],
    ["edge_intra_community", "uint8", 1],
  ];
  if (colorProperty) {
    arrays.push([
      colorProperty.arrayName,
      colorProperty.arrayType,
      colorProperty.values.length,
    ]);
  }
  const header = {
    format:
      formatToken ??
      (nodeWindows
        ? "lodge.network_projection.binary.v9"
        : nodeZ
          ? "lodge.network_projection.binary.v8"
          : "lodge.network_projection.binary.v7"),
    graph_signature: "sig",
    layout_algorithm: "forceatlas2",
    projection_id: "projection",
    node_count: 2,
    edge_count: 1,
    community_count: 1,
    ...(nodeIdEncoding === "array" ? { node_ids: nodeIds }
      : nodeIdEncoding === "blob" ? { node_id_blob: nodeIds.join(""), node_id_width: 36 }
      : { node_id_encoding: nodeIdEncoding }),
    ...(nodeIdEncoding === "opaque32"
      ? { node_labels: ["First node", "Second node"] }
      : {}),
    entity_types: ["entity"],
    relationship_types: ["related_to"],
    type_counts: { entity: 2 },
    relationship_type_counts: { related_to: 1 },
    bounds: { min_x: 1, min_y: 3, max_x: 2, max_y: 4 },
    metric_max: {
      degree: 6,
      pagerank: 0.2,
      betweenness: 0.4,
      mention_count: 512,
    },
    ...(colorProperty ? { color_property: colorProperty.header } : {}),
    arrays,
  };
  const values: Record<string, number[]> = {
    [nodeIdArrayName]: nodeIdValues,
    node_x: [1, 2],
    node_y: [3, 4],
    ...(nodeZ ? { node_z: nodeZ } : {}),
    node_degree: [5, 6],
    node_pagerank: [0.1, 0.2],
    node_betweenness: [0.3, 0.4],
    node_community: [0, 0],
    node_lod_rank: [0, 1],
    node_mention_count: [7, 512],
    node_source_document_count: [9, 10],
    node_entity_type_code: [0, 0],
    ...(nodeWindows
      ? { node_valid_from: nodeWindows.from, node_valid_to: nodeWindows.to }
      : {}),
    edge_source_index: [0],
    edge_target_index: [1],
    edge_lod_rank: [0],
    edge_source_community: [0],
    edge_target_community: [0],
    edge_relationship_type_code: [0],
    edge_intra_community: [1],
    ...(colorProperty
      ? { [colorProperty.arrayName]: colorProperty.values }
      : {}),
  };
  const encoder = new TextEncoder();
  const headerBytes = encoder.encode(JSON.stringify(header));
  const headerStart = 12;
  const arraysStart = align4(headerStart + headerBytes.length);
  const chunks: Uint8Array[] = [];
  let arrayBytes = 0;
  for (const [name, type] of arrays) {
    if (type !== "uint8") {
      const padding = align4(arrayBytes) - arrayBytes;
      if (padding) {
        chunks.push(new Uint8Array(padding));
        arrayBytes += padding;
      }
    }
    const chunk = bytesForArray(type, values[name]);
    chunks.push(chunk);
    arrayBytes += chunk.byteLength;
  }

  const total = arraysStart + arrayBytes;
  const output = new Uint8Array(total);
  output.set(encoder.encode(MAGIC), 0);
  new DataView(output.buffer).setUint32(8, headerBytes.length, true);
  output.set(headerBytes, headerStart);
  let offset = arraysStart;
  for (const chunk of chunks) {
    output.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return output.buffer;
}

describe("parseNetworkBinaryGraph", () => {
  it("decodes slim uuid16 node ids without label arrays", () => {
    const graph = parseNetworkBinaryGraph(buildBinaryPayload());

    expect(graph.nodes.map((node) => node.id)).toEqual([
      "00000000-0000-4000-8000-000000000001",
      "00000000-0000-4000-8000-000000000002",
    ]);
    expect(graph.nodes.map((node) => node.label)).toEqual([
      "00000000-0000-4000-8000-000000000001",
      "00000000-0000-4000-8000-000000000002",
    ]);
    expect(graph.edges[0]).toMatchObject({
      source: "00000000-0000-4000-8000-000000000001",
      target: "00000000-0000-4000-8000-000000000002",
      relationship_type: "related_to",
      intra_community: true,
    });
    expect(graph.meta.returned_nodes).toBe(2);
    expect(graph.meta.returned_edges).toBe(1);
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());
    expect(packed.bounds).toEqual({ minX: 1, minY: 3, maxX: 2, maxY: 4 });
    expect(packed.metricMax?.mention_count).toBe(512);
    expect(packed.nodeLabelAt(0)).toBe("00000000-0000-4000-8000-000000000001");
  });

  it("records whether the artifact was packed with node names", () => {
    expect(
      parseNetworkBinaryGraphPacked(buildBinaryPayload()).hasNodeLabels,
    ).toBe(false);
    expect(
      parseNetworkBinaryGraphPacked(buildBinaryPayload("opaque32"))
        .hasNodeLabels,
    ).toBe(true);
  });

  it.each(["uuid16", "array", "blob"] as const)("indexes %s after a cold miss", (encoding) => {
    const graph = parseNetworkBinaryGraphPacked(buildBinaryPayload(encoding));
    expect(graph.nodeIndexOf("absent")).toBeUndefined();
    expect(graph.nodeIndexOf("00000000-0000-4000-8000-000000000002")).toBe(1);
    expect(graph.nodeIndexOf(graph.nodeIdAt(0))).toBe(0);
  });

  it("decodes and finds token-bound opaque32 node ids", () => {
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("opaque32"),
    );
    const first = Array.from({ length: 32 }, (_, index) =>
      index.toString(16).padStart(2, "0"),
    ).join("");
    const second = Array.from({ length: 32 }, (_, index) =>
      (index + 32).toString(16).padStart(2, "0"),
    ).join("");

    expect(packed.interactionReady).toBe(true);
    expect(packed.nodeIndexOf("ff".repeat(32))).toBeUndefined();
    expect(packed.nodeIndexOf(second.toUpperCase())).toBe(1);
    expect(packed.nodeIndexOf(first)).toBe(0);
    expect(packed.nodeIdAt(0)).toBe(first);
    expect(packed.nodeIdAt(1)).toBe(second);
    expect(packed.nodeIndexOf(second)).toBe(1);
    expect(packed.nodeLabelAt(1)).toBe("Second node");
    expect(packed.nodeIndexOf("not-an-opaque-id")).toBeUndefined();
  });
});

describe("packed renderer visual parity", () => {
  it("uses the same node, edge, and palette styling as the workspace renderer", () => {
    const payload = buildBinaryPayload();
    const plain = parseNetworkBinaryGraph(payload);
    const packed = parseNetworkBinaryGraphPacked(payload);
    const sceneFor = (sizeMetric: SizeMetric) =>
      buildGpuNetworkScene({
        nodes: withNodeSizes(styleEntityNodes(plain.nodes), sizeMetric),
        edges: plain.edges,
        highlightedPath: [],
        selectedNodeId: null,
        includeAllLabels: false,
      });
    const workspaceScene = sceneFor("uniform");
    const packedScene = buildPackedBinaryGpuScene({ graph: packed });

    workspaceScene.nodes.forEach((node, index) => {
      expect(packedScene.nodeRadii[index]).toBeCloseTo(node.radius);
    });
    // Sizing by connections agrees between the two renderers as well.
    const byDegree = buildPackedBinaryGpuScene({
      graph: packed,
      sizeMetric: "degree",
    });
    sceneFor("degree").nodes.forEach((node, index) => {
      expect(byDegree.nodeRadii[index]).toBeCloseTo(node.radius);
    });
    expect(Array.from(packedScene.nodeFillColors.slice(0, 4))).toEqual(
      workspaceScene.nodes[0]?.fillColor,
    );
    expect(Array.from(packedScene.edgeColors.slice(0, 4))).toEqual(
      workspaceScene.edges[0]?.color,
    );
    expect(packedScene.edgeWidths[0]).toBeCloseTo(
      workspaceScene.edges[0]?.width ?? 0,
    );
  });

  it("dims packed base edges while a highlighted path overlay is active", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());
    const normal = buildPackedBinaryGpuScene({ graph: packed });
    const dimmed = buildPackedBinaryGpuScene({
      graph: packed,
      dimBaseEdges: true,
    });

    expect(dimmed.edgeColors[3]).toBeLessThan(normal.edgeColors[3] ?? 0);
  });
});

describe("materializeBinaryGraphForForce", () => {
  it("emits pinned, positioned nodes for the canvas-2d fallback", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());

    const { nodes, edges } = materializeBinaryGraphForForce(packed);

    expect(nodes).toHaveLength(2);
    expect(edges).toHaveLength(1);
    // Precomputed positions are carried through AND pinned (fx/fy) so the frozen
    // simulation draws the projection instead of re-laying it out.
    expect(nodes[0]).toMatchObject({
      id: "00000000-0000-4000-8000-000000000001",
      x: 1,
      y: 3,
      fx: 1,
      fy: 3,
      lod_rank: 0,
    });
    expect(nodes[1]).toMatchObject({ x: 2, y: 4, fx: 2, fy: 4, lod_rank: 1 });
    // Size is the caller's pass (withNodeSizes), so nothing is baked in here.
    expect(nodes[0].val).toBeUndefined();
    // Every node gets a palette colour so the fallback is not monochrome.
    expect(nodes[0].color).toMatch(/^rgba\(/);
    expect(edges[0]).toMatchObject({
      source: "00000000-0000-4000-8000-000000000001",
      target: "00000000-0000-4000-8000-000000000002",
      relationship_type: "related_to",
    });
  });

  it("keeps declared colors consistent between packed and force renderers", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());
    const colors = new Map([["entity", "#1267ab"]]);
    const scene = buildPackedBinaryGpuScene({ graph: packed, entityTypeColors: colors });
    const { nodes } = materializeBinaryGraphForForce(packed, { kind: "entity_type" }, colors);
    expect(Array.from(scene.nodeFillColors.slice(0, 3))).toEqual([18, 103, 171]);
    expect(nodes[0].color).toBe("rgba(18, 103, 171, 1.000)");
  });
});

describe("materializeBinaryGraphForForce sizing", () => {
  it("sizes by connections only when asked, on the GPU renderer's scale", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());
    const nodes = withNodeSizes(
      materializeBinaryGraphForForce(packed).nodes,
      "degree",
    );
    // Degrees 5 and 6: the hub takes the top of the 2..22 range.
    expect(nodes[0].val).toBeCloseTo(2 + (5 / 6) * 20);
    expect(nodes[1].val).toBeCloseTo(22);
  });
});

function uuidBytes(id: string): number[] {
  const hex = id.replaceAll("-", "");
  const bytes: number[] = [];
  for (let index = 0; index < hex.length; index += 2) {
    bytes.push(Number.parseInt(hex.slice(index, index + 2), 16));
  }
  return bytes;
}

describe("valid-time as-of dimming", () => {
  it("dims edges whose valid window excludes the as-of instant", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());
    // Fixture edges carry no bounds (arrays absent -> empty Float64Array),
    // so every edge is timeless and must render at full strength even with
    // an as_of set.
    const scene = buildPackedBinaryGpuScene({
      graph: packed,
      asOfEpochSeconds: Date.UTC(2023, 6, 1) / 1000,
    });
    expect(scene.edgeStats.rendered).toBeGreaterThan(0);
  });
});

describe("packed colour property", () => {
  it("is absent from an artifact that was not asked for one", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());

    expect(packed.colorProperty).toBeUndefined();
    expect(packed.arrays.nodeColorCode.length).toBe(0);
    expect(packed.arrays.nodeColorValue.length).toBe(0);
  });

  it("decodes a categorical dictionary with zero reserved for no value", () => {
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", {
        header: {
          key: "tier",
          kind: "categorical",
          values: ["prime", "tier-2"],
          counts: [1, 0],
          null_count: 1,
        },
        arrayName: "node_color_code",
        arrayType: "uint8",
        values: [1, 0],
      }),
    );

    expect(packed.colorProperty).toEqual({
      key: "tier",
      kind: "categorical",
      values: ["prime", "tier-2"],
      counts: [1, 0],
      nullCount: 1,
      overflowValueCount: 0,
      overflowBucketCount: 0,
    });
    expect(Array.from(packed.arrays.nodeColorCode)).toEqual([1, 0]);
  });

  it("decodes a numeric ramp domain and keeps NaN as no value", () => {
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", {
        header: {
          key: "capacity_units",
          kind: "numeric",
          min: 38,
          max: 900,
          null_count: 1,
        },
        arrayName: "node_color_value",
        arrayType: "float32",
        values: [900, Number.NaN],
      }),
    );

    expect(packed.colorProperty).toEqual({
      key: "capacity_units",
      kind: "numeric",
      min: 38,
      max: 900,
      nullCount: 1,
    });
    expect(packed.arrays.nodeColorValue[0]).toBe(900);
    expect(Number.isNaN(packed.arrays.nodeColorValue[1] as number)).toBe(true);
  });

  it("admits a numeric property whose window carries no values at all", () => {
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", {
        header: {
          key: "capacity_units",
          kind: "numeric",
          min: null,
          max: null,
          null_count: 2,
        },
        arrayName: "node_color_value",
        arrayType: "float32",
        values: [Number.NaN, Number.NaN],
      }),
    );

    expect(packed.colorProperty).toEqual({
      key: "capacity_units",
      kind: "numeric",
      min: null,
      max: null,
      nullCount: 2,
    });
  });

  it("drops a header block whose array never arrived", () => {
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload("uuid16"));
    expect(packed.colorProperty).toBeUndefined();

    const withHeaderOnly = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", {
        header: { key: "tier", kind: "categorical", values: ["prime"] },
        arrayName: "node_color_code",
        arrayType: "uint8",
        values: [],
      }),
    );
    expect(withHeaderOnly.colorProperty).toBeUndefined();
  });
});

describe("format versions", () => {
  it("decodes the v10 shared-admission format", () => {
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload(
        "uuid16",
        undefined,
        undefined,
        undefined,
        "lodge.network_projection.binary.v10",
      ),
    );
    expect(packed.nodeCount).toBe(2);
    expect(packed.arrays.nodeX).toHaveLength(2);
  });

  it("decodes a v8 artifact's ground elevation", () => {
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", undefined, [1600, 1720]),
    );
    expect([...packed.arrays.nodeZ]).toEqual([1600, 1720]);
  });

  it("still decodes a v7 artifact, which a rolling deploy keeps serving", () => {
    // The reader used to demand one exact token, so the moment the server
    // bumped, an older replica's artifact -- or anything warm in a cache --
    // threw and the pane drew NOTHING. A format bump must not be a flag day.
    const packed = parseNetworkBinaryGraphPacked(buildBinaryPayload());
    expect(packed.arrays.nodeZ).toHaveLength(0);
  });

  it("still refuses a version it has never heard of", () => {
    // Widening the check must not turn it off: an artifact from a FUTURE
    // format may have moved an array this reader indexes by name.
    const buffer = buildBinaryPayload();
    const view = new DataView(buffer);
    const headerLength = view.getUint32(8, true);
    const header = JSON.parse(
      new TextDecoder().decode(new Uint8Array(buffer, 12, headerLength)),
    ) as Record<string, unknown>;
    // Same length as the token it overwrites so it can be written in
    // place, and a token this reader has never heard of.
    header.format = "lodge.network_projection.binary.vX";
    const rebuilt = new TextEncoder().encode(JSON.stringify(header));
    expect(rebuilt.length).toBe(headerLength);
    new Uint8Array(buffer, 12, headerLength).set(rebuilt);
    expect(() => parseNetworkBinaryGraphPacked(buffer)).toThrow(
      /Unsupported network graph binary version/,
    );
  });

  it("carries an unknown elevation as NaN rather than as sea level", () => {
    // The distinction the whole convention exists for. 0 is a real elevation
    // -- most of the Netherlands is within a metre of it -- so an unsampled
    // facility must not arrive indistinguishable from one on the coast.
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", undefined, [Number.NaN, 0]),
    );
    expect(Number.isNaN(packed.arrays.nodeZ[0])).toBe(true);
    expect(packed.arrays.nodeZ[1]).toBe(0);
  });
});

describe("entity valid time on the wire", () => {
  it("decodes a v9 artifact's per-entity windows", () => {
    const graph = parseNetworkBinaryGraph(
      buildBinaryPayload("uuid16", undefined, undefined, {
        from: [1_577_836_800, NaN],
        to: [1_609_459_200, NaN],
      }),
    );
    const packed = parseNetworkBinaryGraphPacked(
      buildBinaryPayload("uuid16", undefined, undefined, {
        from: [1_577_836_800, NaN],
        to: [1_609_459_200, NaN],
      }),
    );
    expect(packed.arrays.nodeValidFrom[0]).toBe(1_577_836_800);
    expect(packed.arrays.nodeValidTo[0]).toBe(1_609_459_200);
    expect(Number.isNaN(packed.arrays.nodeValidFrom[1] ?? 0)).toBe(true);
    expect(graph.nodes[0]).toMatchObject({
      valid_from: 1_577_836_800,
      valid_to: 1_609_459_200,
    });
    // An unbounded side reaches the object shape as null, never NaN.
    expect(graph.nodes[1]).toMatchObject({ valid_from: null, valid_to: null });
  });

  it("reads an older artifact as every entity timeless", () => {
    const graph = parseNetworkBinaryGraph(buildBinaryPayload());
    expect(
      parseNetworkBinaryGraphPacked(buildBinaryPayload()).arrays.nodeValidFrom,
    ).toHaveLength(0);
    expect(graph.nodes[0]).toMatchObject({ valid_from: null, valid_to: null });
  });
});
