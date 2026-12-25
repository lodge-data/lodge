import type { GraphEdge, GraphMeta, GraphResponse, NodeMetric } from "./types";
import { defineSourceText } from "@/lib/i18n";

const MAGIC = "LDGNGP1\0";
/**
 * Formats this reader accepts, newest first.
 *
 * A SET rather than one string, and that is a deliberate change of stance. The
 * reader used to demand an exact match, so the day the server bumped the
 * version every artifact already in a cache -- and every projection not yet
 * rebuilt -- threw and the pane drew nothing at all. A format bump is not a
 * flag day: v8 adds one optional array and changes nothing a v7 reader
 * understood, so a v7 artifact is a v8 artifact with no elevation, and v9
 * adds the node valid-time pair the same way (absent = every node timeless).
 */
const FORMATS: ReadonlySet<string> = new Set([
  "lodge.network_projection.binary.v10",
  "lodge.network_projection.binary.v9",
  "lodge.network_projection.binary.v8",
  "lodge.network_projection.binary.v7",
]);

/** Coordinate space an artifact was packed in. Always read from the header's
 *  ``coordinate_space`` and never inferred from which arrays are present: a
 *  reader that guesses eventually guesses wrong, and the failure mode is
 *  force-layout coordinates drawn as longitudes on a basemap. */
export type BinaryCoordinateSpace = "projection" | "lnglat";

/** ``0`` model-inferred, ``1`` source-backed. Mirrors the server's
 *  ``evidence_class`` column, which is the single definition of the rule. */
export const EVIDENCE_CLASS_MODEL_INFERRED = 0;
export const EVIDENCE_CLASS_SOURCE_BACKED = 1;

export interface GeoPlacementCounts {
  /** Nodes in the projection that carry real coordinates. */
  placed: number;
  /** Nodes whose type declares a geo binding but that resolved no point. */
  unplaceable: number;
  /** ``placement_reason`` histogram; sums to ``unplaceable``. Absent on the
   *  window artifact, which does not pay for the breakdown per viewport. */
  byReason?: Record<string, number>;
}

/**
 * The colour property an artifact was packed with, when one was asked for.
 *
 * Two shapes, because the two kinds are read differently and mixing them
 * behind one optional-everything record is how a numeric ramp ends up drawn
 * from a value table. Categorical values are dictionary-encoded into
 * ``node_color_code``: ``0`` means the node has no value for the property, and
 * code ``k`` names ``values[k - 1]``. A dedicated zero rather than a
 * past-the-end sentinel keeps the meaning of "unset" independent of the
 * dictionary width. Numeric values live in ``node_color_value`` as float32,
 * where ``NaN`` means unset — an unset capacity must never read as zero.
 */
export type PackedColorProperty =
  | {
      key: string;
      kind: "categorical";
      /** Dictionary, in code order. ``values[k - 1]`` is the value for code k.
       *  Empty is a real answer: no node in this window carries the property. */
      values: string[];
      /** Per-value counts inside this artifact, aligned with ``values``. */
      counts: number[];
      /** Nodes in this artifact with no value for the property. */
      nullCount: number;
      /** Distinct values past the named dictionary, coloured via hashed
       *  overflow buckets. Absent (0) when the dictionary names everything. */
      overflowValueCount: number;
      /** How many bucket codes follow the named range; codes in
       *  (values.length, values.length + this] are legitimate colours the
       *  legend cannot name individually. */
      overflowBucketCount: number;
    }
  | {
      key: string;
      kind: "numeric";
      /** Ramp domain, computed server-side over the artifact's own nodes so
       *  the client never makes a second pass to find it. Equal min and max is
       *  a legitimate single-valued window; ``null`` on both is the equally
       *  legitimate window in which nothing carries the property at all. */
      min: number | null;
      max: number | null;
      nullCount: number;
    };

export interface GeoBoundingBox {
  minLon: number;
  minLat: number;
  maxLon: number;
  maxLat: number;
}

const BYTE_HEX = Array.from({ length: 256 }, (_, value) =>
  value.toString(16).padStart(2, "0"),
);

interface BinaryHeader {
  format: string;
  coordinate_space?: BinaryCoordinateSpace;
  geo_placement_signature?: string | null;
  geo_placement?: {
    placed?: number;
    unplaceable?: number;
    by_reason?: Record<string, number>;
  };
  in_bbox_placed_count?: number;
  bbox?: {
    min_lon: number;
    min_lat: number;
    max_lon: number;
    max_lat: number;
  };
  graph_signature: string;
  layout_algorithm: string;
  projection_id: string;
  node_count: number;
  edge_count: number;
  total_node_count?: number;
  total_edge_count?: number;
  render_mode?: "full" | "overview" | "id_map";
  interaction_ready?: boolean;
  community_count: number;
  node_ids?: string[];
  node_id_blob?: string;
  node_id_width?: number;
  node_id_encoding?: "array" | "blob36" | "uuid16" | "opaque32";
  node_labels?: string[];
  edge_ids?: string[];
  entity_types: string[];
  relationship_types: string[];
  type_counts: Record<string, number>;
  relationship_type_counts: Record<string, number>;
  bounds?: { min_x: number; min_y: number; max_x: number; max_y: number };
  metric_max?: Partial<
    Record<"degree" | "pagerank" | "betweenness" | "mention_count", number>
  >;
  graph_window?: GraphMeta["graph_window"];
  color_property?: {
    key: string;
    kind: "categorical" | "numeric";
    values?: string[];
    counts?: number[];
    min?: number | null;
    max?: number | null;
    null_count?: number;
    overflow_value_count?: number;
    overflow_bucket_count?: number;
  };
  arrays: Array<[string, string, number]>;
}

type ParsedArrays = Record<
  string,
  | Float32Array
  | Uint32Array
  | Float64Array
  | Uint16Array
  | Int32Array
  | Int16Array
  | Uint8Array
>;

export type UnsignedMetricArray = Uint32Array | Uint16Array | Uint8Array;
type SignedMetricArray = Int32Array | Int16Array;

export interface PackedNetworkBinaryGraph {
  nodeCount: number;
  edgeCount: number;
  meta: GraphMeta;
  entityTypes: string[];
  relationshipTypes: string[];
  interactionReady: boolean;
  /** False when the artifact was packed without node names (relational
   *  windows are, to keep the server's streaming builder); its labels then
   *  fall back to ids until names are attached by id. Absent means named. */
  hasNodeLabels?: boolean;
  /** ``projection`` for force-layout artifacts, ``lnglat`` for geographic
   *  ones. Pre-v7 artifacts do not exist any more, but the field defaults to
   *  ``projection`` so a reader never has to branch on its absence. */
  coordinateSpace: BinaryCoordinateSpace;
  /** Placement freshness token, ``lnglat`` only. Distinct from
   *  ``graph_signature``: a corrected coordinate moves this and nothing else. */
  geoPlacementSignature?: string | null;
  /** Project-wide placement counts. Present on every ``lnglat`` artifact. */
  geoPlacement?: GeoPlacementCounts;
  /** Placed nodes inside the requested viewport, before the node budget cut
   *  the window down. The denominator of "showing N of M in view". */
  inBboxPlacedCount?: number;
  /** The viewport the server actually served, after quantization. */
  bbox?: GeoBoundingBox;
  bounds?: { minX: number; minY: number; maxX: number; maxY: number };
  /** Set only when the request named a ``color_property`` AND the server
   *  packed it. Absent on every default artifact, which is what keeps the
   *  common case free of the extra array and the extra cache dimension. */
  colorProperty?: PackedColorProperty;
  metricMax?: Partial<Record<NodeMetric, number>>;
  arrays: {
    nodeX: Float32Array;
    nodeY: Float32Array;
    /** Ground elevation in metres, aligned with ``nodeX``/``nodeY``.
     *
     *  ``NaN`` where the elevation is unknown, which is the format's existing
     *  convention for an absent value (``edgeValidFrom`` does the same). Never
     *  0 for unknown: on 1,700 m ground a mark at 0 is 1,700 m underground,
     *  which renders confidently and is wrong.
     *
     *  EMPTY on a v7 artifact, and empty is legal on v8 too -- a projection
     *  built before the elevation pass ran, or from a deployment with no
     *  terrain source, has no elevation for any node. */
    nodeZ: Float32Array;
    /** Residue of the float64 coordinate that ``nodeX`` could not hold, for
     *  deck.gl's ``instancePositions64Low`` path. ``lnglat`` only; empty in
     *  the projection space, where float32 is already finer than the layout.
     *  Reconstructed value is ``nodeX[i] + nodeXLow[i]``. */
    nodeXLow: Float32Array;
    nodeYLow: Float32Array;
    nodeDegree: UnsignedMetricArray;
    nodePagerank: Float32Array;
    nodeBetweenness: Float32Array;
    nodeCommunity: SignedMetricArray;
    nodeLodRank: Uint32Array;
    nodeMentionCount: UnsignedMetricArray;
    nodeSourceDocumentCount: UnsignedMetricArray;
    nodeEntityTypeCode: UnsignedMetricArray;
    /** Dictionary codes for a categorical colour property; empty otherwise.
     *  ``0`` is "no value" — see ``PackedColorProperty``. */
    nodeColorCode: UnsignedMetricArray;
    /** Values for a numeric colour property; empty otherwise. ``NaN`` is
     *  "no value", which is why this is never read without checking. */
    nodeColorValue: Float32Array;
    /** The entity's own valid-time window in epoch seconds; NaN = unbounded on
     *  that side (a timeless entity is NaN on both). Empty on a pre-v9
     *  artifact, which means every entity is timeless. */
    nodeValidFrom: Float64Array;
    nodeValidTo: Float64Array;
    edgeSourceIndex: Uint32Array;
    edgeTargetIndex: Uint32Array;
    edgeLodRank: Uint32Array;
    edgeSourceCommunity: SignedMetricArray;
    edgeTargetCommunity: SignedMetricArray;
    edgeRelationshipTypeCode: UnsignedMetricArray;
    edgeIntraCommunity: Uint8Array;
    /** Epoch seconds; NaN = unbounded on that side (timeless edge: both NaN). */
    edgeValidFrom: Float64Array;
    edgeValidTo: Float64Array;
    /** ``0`` model-inferred, ``1`` source-backed. Stripped from public embed
     *  artifacts, so an empty array means "not disclosed", not "all inferred";
     *  renderers must check the length before splitting on it. */
    edgeEvidenceClass: Uint8Array;
  };
  nodeIdAt: (index: number) => string;
  nodeIndexOf: (id: string) => number | undefined;
  nodeLabelAt: (index: number) => string;
  entityTypeAt: (index: number) => string;
  edgeIdAt: (index: number) => string;
}

/** A packed bound as the object shape wants it: NaN means unbounded. */
function boundOrNull(value: number | undefined): number | null {
  return value === undefined || Number.isNaN(value) ? null : value;
}

export function parseNetworkBinaryGraph(buffer: ArrayBuffer): GraphResponse {
  const packed = parseNetworkBinaryGraphPacked(buffer);
  const {
    nodeX,
    nodeY,
    nodeDegree,
    nodePagerank,
    nodeBetweenness,
    nodeCommunity,
    nodeLodRank,
    nodeMentionCount,
    nodeSourceDocumentCount,
    nodeValidFrom,
    nodeValidTo,
    edgeSourceIndex,
    edgeTargetIndex,
    edgeLodRank,
    edgeSourceCommunity,
    edgeTargetCommunity,
    edgeRelationshipTypeCode,
    edgeIntraCommunity,
    edgeValidFrom,
    edgeValidTo,
  } = packed.arrays;

  const nodeIds = new Array<string>(packed.nodeCount);
  const nodes: GraphResponse["nodes"] = new Array(packed.nodeCount);
  for (let index = 0; index < packed.nodeCount; index += 1) {
    const id = packed.nodeIdAt(index);
    nodeIds[index] = id;
    nodes[index] = {
      id,
      label: packed.nodeLabelAt(index),
      entity_type: packed.entityTypeAt(index),
      mention_count: nodeMentionCount[index] ?? 0,
      source_document_count: nodeSourceDocumentCount[index] ?? 0,
      valid_from: boundOrNull(nodeValidFrom[index]),
      valid_to: boundOrNull(nodeValidTo[index]),
      metrics: {
        degree: nodeDegree[index] ?? 0,
        pagerank: nodePagerank[index] ?? 0,
        betweenness: nodeBetweenness[index] ?? 0,
        community: nodeCommunity[index] ?? 0,
      },
      x: nodeX[index] ?? 0,
      y: nodeY[index] ?? 0,
      lod_rank: nodeLodRank[index] ?? index,
    };
  }

  const edges: GraphEdge[] = [];
  for (let index = 0; index < edgeSourceIndex.length; index += 1) {
    const sourceIndex = edgeSourceIndex[index] ?? 0;
    const targetIndex = edgeTargetIndex[index] ?? 0;
    edges.push({
      id: packed.edgeIdAt(index),
      source: nodeIds[sourceIndex] ?? String(sourceIndex),
      target: nodeIds[targetIndex] ?? String(targetIndex),
      source_index: sourceIndex,
      target_index: targetIndex,
      relationship_type:
        packed.relationshipTypes[edgeRelationshipTypeCode[index] ?? 0] ??
        "related_to",
      lod_rank: edgeLodRank[index] ?? index,
      source_community: edgeSourceCommunity[index] ?? 0,
      target_community: edgeTargetCommunity[index] ?? 0,
      intra_community: (edgeIntraCommunity[index] ?? 0) === 1,
      valid_from: Number.isNaN(edgeValidFrom[index] ?? NaN)
        ? null
        : (edgeValidFrom[index] as number),
      valid_to: Number.isNaN(edgeValidTo[index] ?? NaN)
        ? null
        : (edgeValidTo[index] as number),
    });
  }

  return {
    nodes,
    edges,
    meta: packed.meta,
  };
}

export function parseNetworkBinaryGraphPacked(
  buffer: ArrayBuffer,
): PackedNetworkBinaryGraph {
  const view = new DataView(buffer);
  const magic = new TextDecoder().decode(new Uint8Array(buffer, 0, 8));
  if (magic !== MAGIC) {
    throw new Error(
      defineSourceText("Unsupported network graph binary format"),
    );
  }
  const headerLength = view.getUint32(8, true);
  const headerStart = 12;
  const headerEnd = headerStart + headerLength;
  const header = JSON.parse(
    new TextDecoder().decode(new Uint8Array(buffer, headerStart, headerLength)),
  ) as BinaryHeader;
  if (!FORMATS.has(header.format)) {
    throw new Error(
      defineSourceText("Unsupported network graph binary version"),
    );
  }

  const arrays = readArrays(buffer, header, align4(headerEnd));
  const nodeUuid = arrays.node_uuid as Uint8Array | undefined;
  const nodeOpaque = arrays.node_opaque as Uint8Array | undefined;
  const hasNodeIds = Boolean(
    header.node_ids ||
    header.node_id_blob ||
    (header.node_id_encoding === "uuid16" && nodeUuid) ||
    (header.node_id_encoding === "opaque32" && nodeOpaque),
  );
  const interactionReady = header.interaction_ready ?? hasNodeIds;
  const nodeCount = header.node_ids?.length ?? header.node_count;
  const opaque = header.node_id_encoding === "opaque32" && nodeOpaque;
  const uuid = header.node_id_encoding === "uuid16" && nodeUuid;
  const width = header.node_id_width ?? 36;
  const blob = header.node_id_blob ?? "";
  const capacity = header.node_ids?.length ?? (uuid
    ? Math.floor(uuid.length / 16)
    : opaque
      ? Math.floor(opaque.length / 32)
      : Math.floor(blob.length / width));
  const idCount = Math.min(nodeCount, capacity);
  const decoded = new Map<number, string>();
  const indices = new Map<string, number>();
  const nodeIdAt = (index: number): string => {
    if (!hasNodeIds) return `__overview:${index}`;
    if (index < 0 || index >= idCount) return String(index);
    if (header.node_ids) return header.node_ids[index];
    const cached = decoded.get(index);
    if (cached !== undefined) return cached;
    const id = uuid
      ? uuidStringAt(uuid, index)
      : opaque
        ? hexStringAt(opaque, index, 32)
        : blob.slice(index * width, (index + 1) * width);
    decoded.set(index, id);
    indices.set(id, index);
    return id;
  };

  // A layer may reference thousands of records outside this projection.
  // Advance one cursor per artifact so every row is indexed at most once,
  // even when none of the requested IDs exist. Never retain misses.
  let indexed = 0;
  const nodeIndexOf = (id: string): number | undefined => {
    if (!hasNodeIds) return undefined;
    if (opaque && !/^[0-9a-f]{64}$/i.test(id)) return undefined;
    const key = opaque ? id.toLowerCase() : id;
    const cached = indices.get(key);
    if (cached !== undefined) return cached;
    while (indexed < idCount) {
      const row = indexed++;
      const value = nodeIdAt(row);
      if (header.node_ids) indices.set(value, row);
      if (value === key) return row;
    }
    return undefined;
  };
  const nodeX =
    (arrays.node_x as Float32Array | undefined) ?? new Float32Array(0);
  const nodeY =
    (arrays.node_y as Float32Array | undefined) ?? new Float32Array(0);
  const nodeXLow =
    (arrays.node_x_low as Float32Array | undefined) ?? new Float32Array(0);
  const nodeYLow =
    (arrays.node_y_low as Float32Array | undefined) ?? new Float32Array(0);
  // Absent on v7 and legal to be absent on v8: a projection built before the
  // elevation pass ran has no elevation for any node, which is a different
  // fact from every node being at sea level and is read as unknown.
  const nodeZ =
    (arrays.node_z as Float32Array | undefined) ?? new Float32Array(0);
  const nodeDegree =
    (arrays.node_degree as UnsignedMetricArray | undefined) ??
    new Uint8Array(0);
  const nodePagerank =
    (arrays.node_pagerank as Float32Array | undefined) ?? new Float32Array(0);
  const nodeBetweenness =
    (arrays.node_betweenness as Float32Array | undefined) ??
    new Float32Array(0);
  const nodeCommunity =
    (arrays.node_community as SignedMetricArray | undefined) ??
    new Int16Array(0);
  const nodeLodRank =
    (arrays.node_lod_rank as Uint32Array | undefined) ?? new Uint32Array(0);
  const nodeMentionCount =
    (arrays.node_mention_count as UnsignedMetricArray | undefined) ??
    new Uint8Array(0);
  const nodeSourceDocumentCount =
    (arrays.node_source_document_count as UnsignedMetricArray | undefined) ??
    new Uint8Array(0);
  const nodeEntityTypeCode =
    (arrays.node_entity_type_code as UnsignedMetricArray | undefined) ??
    new Uint8Array(0);
  const nodeColorCode =
    (arrays.node_color_code as UnsignedMetricArray | undefined) ??
    new Uint8Array(0);
  const nodeColorValue =
    (arrays.node_color_value as Float32Array | undefined) ??
    new Float32Array(0);
  const colorProperty = readColorProperty(
    header,
    nodeColorCode,
    nodeColorValue,
  );

  const nodeValidFrom =
    (arrays.node_valid_from as Float64Array | undefined) ?? new Float64Array(0);
  const nodeValidTo =
    (arrays.node_valid_to as Float64Array | undefined) ?? new Float64Array(0);
  const edgeSourceIndex =
    (arrays.edge_source_index as Uint32Array | undefined) ?? new Uint32Array(0);
  const edgeTargetIndex =
    (arrays.edge_target_index as Uint32Array | undefined) ?? new Uint32Array(0);
  const edgeLodRank =
    (arrays.edge_lod_rank as Uint32Array | undefined) ?? new Uint32Array(0);
  const edgeSourceCommunity =
    (arrays.edge_source_community as SignedMetricArray | undefined) ??
    new Int16Array(0);
  const edgeTargetCommunity =
    (arrays.edge_target_community as SignedMetricArray | undefined) ??
    new Int16Array(0);
  const edgeRelationshipTypeCode =
    (arrays.edge_relationship_type_code as UnsignedMetricArray | undefined) ??
    new Uint8Array(0);
  const edgeIntraCommunity =
    (arrays.edge_intra_community as Uint8Array | undefined) ??
    new Uint8Array(0);
  const edgeValidFrom =
    (arrays.edge_valid_from as Float64Array | undefined) ?? new Float64Array(0);
  const edgeValidTo =
    (arrays.edge_valid_to as Float64Array | undefined) ?? new Float64Array(0);
  const edgeEvidenceClass =
    (arrays.edge_evidence_class as Uint8Array | undefined) ?? new Uint8Array(0);

  const meta: GraphMeta = {
    total_entities: header.total_node_count ?? header.node_count,
    total_relationships: header.total_edge_count ?? header.edge_count,
    returned_nodes: nodeCount,
    returned_edges: edgeSourceIndex.length,
    communities_detected: header.community_count,
    type_counts: header.type_counts,
    relationship_type_counts: header.relationship_type_counts,
    graph_window: header.graph_window ?? {
      mode: "ranked",
      max_nodes: header.node_count,
      max_edges: header.edge_count,
      has_more_nodes: false,
      has_more_edges: false,
    },
    graph_projection: {
      status: "fresh",
      id: header.projection_id,
      signature: header.graph_signature,
      current_signature: header.graph_signature,
      layout_algorithm: header.layout_algorithm,
      node_count: header.node_count,
      edge_count: header.edge_count,
      community_count: header.community_count,
    },
  };
  return {
    nodeCount,
    edgeCount: edgeSourceIndex.length,
    meta,
    entityTypes: header.entity_types,
    relationshipTypes: header.relationship_types,
    interactionReady,
    hasNodeLabels: (header.node_labels?.length ?? 0) > 0,
    coordinateSpace: header.coordinate_space ?? "projection",
    geoPlacementSignature: header.geo_placement_signature ?? null,
    geoPlacement: header.geo_placement && {
      placed: header.geo_placement.placed ?? 0,
      unplaceable: header.geo_placement.unplaceable ?? 0,
      ...(header.geo_placement.by_reason
        ? { byReason: header.geo_placement.by_reason }
        : {}),
    },
    inBboxPlacedCount: header.in_bbox_placed_count,
    bbox: header.bbox && {
      minLon: header.bbox.min_lon,
      minLat: header.bbox.min_lat,
      maxLon: header.bbox.max_lon,
      maxLat: header.bbox.max_lat,
    },
    bounds: header.bounds && {
      minX: header.bounds.min_x,
      minY: header.bounds.min_y,
      maxX: header.bounds.max_x,
      maxY: header.bounds.max_y,
    },
    ...(colorProperty ? { colorProperty } : {}),
    metricMax: header.metric_max,
    arrays: {
      nodeX,
      nodeY,
      nodeZ,
      nodeXLow,
      nodeYLow,
      nodeDegree,
      nodePagerank,
      nodeBetweenness,
      nodeCommunity,
      nodeLodRank,
      nodeMentionCount,
      nodeSourceDocumentCount,
      nodeEntityTypeCode,
      nodeColorCode,
      nodeColorValue,
      nodeValidFrom,
      nodeValidTo,
      edgeSourceIndex,
      edgeTargetIndex,
      edgeLodRank,
      edgeSourceCommunity,
      edgeTargetCommunity,
      edgeRelationshipTypeCode,
      edgeIntraCommunity,
      edgeValidFrom,
      edgeValidTo,
      edgeEvidenceClass,
    },
    nodeIdAt,
    nodeIndexOf,
    nodeLabelAt: (index: number) =>
      header.node_labels?.[index] ?? nodeIdAt(index),
    entityTypeAt: (index: number) =>
      header.entity_types[nodeEntityTypeCode[index] ?? 0] ?? "entity",
    edgeIdAt: (index: number) => header.edge_ids?.[index] ?? String(index),
  };
}

/**
 * The colour-property block, admitted only when the array that carries it
 * actually arrived.
 *
 * A header describing a property whose array is missing would leave every node
 * reading as "no value" while the legend claimed a full value table, which is a
 * wrong map rather than an empty one. Dropping the block instead falls the pane
 * back to entity type, which every artifact can draw.
 */
function readColorProperty(
  header: BinaryHeader,
  nodeColorCode: UnsignedMetricArray,
  nodeColorValue: Float32Array,
): PackedColorProperty | undefined {
  const spec = header.color_property;
  if (!spec || !spec.key) return undefined;
  const nullCount = spec.null_count ?? 0;
  if (spec.kind === "numeric") {
    if (nodeColorValue.length === 0) return undefined;
    const rawMin = spec.min ?? null;
    const rawMax = spec.max ?? null;
    // A domain the server could not compute means nothing in this window
    // carries the property. That is a state the legend has to be able to
    // state, so it is admitted with a null domain rather than dropped and
    // silently reported as "the property has not arrived yet".
    const usable =
      rawMin !== null &&
      rawMax !== null &&
      Number.isFinite(rawMin) &&
      Number.isFinite(rawMax);
    return {
      key: spec.key,
      kind: "numeric",
      min: usable ? rawMin : null,
      max: usable ? rawMax : null,
      nullCount,
    };
  }
  if (nodeColorCode.length === 0) return undefined;
  const values = spec.values ?? [];
  const counts = spec.counts ?? [];
  return {
    key: spec.key,
    kind: "categorical",
    values,
    // Counts are optional on the wire; a missing one is zero rather than a
    // hole, so the legend's count column never renders "undefined".
    counts: values.map((_, index) => counts[index] ?? 0),
    nullCount,
    overflowValueCount: spec.overflow_value_count ?? 0,
    overflowBucketCount: spec.overflow_bucket_count ?? 0,
  };
}

function readArrays(
  buffer: ArrayBuffer,
  header: BinaryHeader,
  startOffset: number,
): ParsedArrays {
  const arrays: ParsedArrays = {};
  let offset = startOffset;
  for (const [name, type, length] of header.arrays) {
    if (type !== "uint8") offset = align4(offset);
    switch (type) {
      case "float32":
        arrays[name] = new Float32Array(buffer, offset, length);
        offset += length * 4;
        break;
      case "uint32":
        arrays[name] = new Uint32Array(buffer, offset, length);
        offset += length * 4;
        break;
      case "uint16":
        arrays[name] = new Uint16Array(buffer, offset, length);
        offset += length * 2;
        break;
      case "int32":
        arrays[name] = new Int32Array(buffer, offset, length);
        offset += length * 4;
        break;
      case "int16":
        arrays[name] = new Int16Array(buffer, offset, length);
        offset += length * 2;
        break;
      case "float64":
        // The payload is 4-byte aligned, but Float64Array views need 8-byte
        // alignment: copy the slice instead of viewing in place.
        arrays[name] = new Float64Array(
          buffer.slice(offset, offset + length * 8),
        );
        offset += length * 8;
        break;
      case "uint8":
        arrays[name] = new Uint8Array(buffer, offset, length);
        offset += length;
        break;
      default:
        throw new Error(
          defineSourceText("Unsupported network graph array type: {value0}", {
            value0: type,
          }),
        );
    }
  }
  return arrays;
}

function align4(value: number): number {
  return value + ((4 - (value % 4)) % 4);
}

function uuidStringAt(bytes: Uint8Array, index: number): string {
  const start = index * 16;
  if (start + 16 > bytes.length) return String(index);
  return (
    hexByte(bytes[start]) +
    hexByte(bytes[start + 1]) +
    hexByte(bytes[start + 2]) +
    hexByte(bytes[start + 3]) +
    "-" +
    hexByte(bytes[start + 4]) +
    hexByte(bytes[start + 5]) +
    "-" +
    hexByte(bytes[start + 6]) +
    hexByte(bytes[start + 7]) +
    "-" +
    hexByte(bytes[start + 8]) +
    hexByte(bytes[start + 9]) +
    "-" +
    hexByte(bytes[start + 10]) +
    hexByte(bytes[start + 11]) +
    hexByte(bytes[start + 12]) +
    hexByte(bytes[start + 13]) +
    hexByte(bytes[start + 14]) +
    hexByte(bytes[start + 15])
  );
}

function hexByte(value: number): string {
  return BYTE_HEX[value] ?? "00";
}

function hexStringAt(bytes: Uint8Array, index: number, width: number): string {
  const start = index * width;
  if (start + width > bytes.length) return String(index);
  let result = "";
  for (let offset = start; offset < start + width; offset += 1) {
    result += hexByte(bytes[offset]);
  }
  return result;
}
