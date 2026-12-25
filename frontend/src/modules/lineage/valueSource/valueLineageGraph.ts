import type { AssetKind } from "@/modules/workspace/api";
import type { LineageEdge, LineageNode, LineageResponse } from "../api";
import { lineageNodeKey } from "../lineageFolding";
import type { TableLineage } from "./valueSourceApi";
import type { ValueSource } from "./valueSourceModel";

/** What one value's lineage graph is drawn from. */
export interface ValueLineageInput {
  /** Every asset upstream of the value's record, back to its original sources. */
  chain: LineageResponse;
  /** The full upstream of each source the record's chain does not reach. */
  sourceChains: readonly LineageResponse[];
  /** What the value was read from. Only these and what feeds them are kept. */
  sources: readonly ValueSource[];
  /** The mapping and connector behind each source table, by table id. */
  tables: ReadonlyMap<string, TableLineage>;
  projectId: string | null;
}

/**
 * The part of the record's lineage that feeds one value: its sources, the
 * mapping that wrote it from a source table and the connector that filled the
 * table, and everything upstream of those, back to the original sources. The
 * result is a plain upstream lineage, so the shared lineage graph draws it.
 */
export function valueLineageGraph({
  chain,
  sourceChains,
  sources,
  tables,
  projectId,
}: ValueLineageInput): LineageResponse {
  const origin = chain.origin;
  const originKey = lineageNodeKey(origin.kind, origin.id);
  const nodes = new Map<string, LineageNode>([[originKey, origin]]);
  const edges = new Map<string, LineageEdge>();
  for (const read of [chain, ...sourceChains]) {
    for (const node of [read.origin, ...read.nodes]) {
      const key = lineageNodeKey(node.kind, node.id);
      if (!nodes.has(key)) nodes.set(key, node);
    }
    for (const edge of read.edges) edges.set(edge.id, edge);
  }

  const linked = (upstream: string, downstream: string) =>
    [...edges.values()].some(
      (edge) =>
        lineageNodeKey(edge.upstream_kind, edge.upstream_id) === upstream &&
        lineageNodeKey(edge.downstream_kind, edge.downstream_id) === downstream,
    );
  const ensureNode = (kind: AssetKind, id: string, name: string | null) => {
    const key = lineageNodeKey(kind, id);
    const known = nodes.get(key);
    if (known) {
      if (known.accessible && !known.name && name) nodes.set(key, { ...known, name });
      return key;
    }
    nodes.set(key, {
      kind,
      id,
      depth: 1,
      project_id: projectId,
      accessible: true,
      name,
      avatar_url: null,
    });
    return key;
  };
  const link = (upstream: LineageNode, downstream: LineageNode, edgeType: string) => {
    const from = lineageNodeKey(upstream.kind, upstream.id);
    const to = lineageNodeKey(downstream.kind, downstream.id);
    if (from === to || linked(from, to)) return;
    const id = `value:${from}->${to}`;
    edges.set(id, {
      id,
      upstream_kind: upstream.kind,
      upstream_id: upstream.id,
      downstream_kind: downstream.kind,
      downstream_id: downstream.id,
      edge_type: edgeType,
      edge_count: 1,
      has_locator_provenance: false,
      granular_edge_sample_id: null,
    });
  };

  const starts: string[] = [];
  for (const source of sources) {
    const kind = source.kind as AssetKind;
    const sourceKey = ensureNode(kind, source.id, source.name);
    starts.push(sourceKey);
    const sourceNode = nodes.get(sourceKey) as LineageNode;
    const table = kind === "datatable" ? tables.get(source.id) : undefined;
    if (table?.connector) {
      const connectorKey = ensureNode("connector", table.connector.id, table.connector.name);
      link(nodes.get(connectorKey) as LineageNode, sourceNode, "synced");
    }
    if (table?.mapping) {
      const mappingKey = ensureNode("tabular_ontology_mapping", table.mapping.id, table.mapping.name);
      const mapping = nodes.get(mappingKey) as LineageNode;
      starts.push(mappingKey);
      // The mapping is what wrote the value, so the table reaches the record
      // through it rather than directly.
      for (const [id, edge] of edges) {
        if (
          lineageNodeKey(edge.upstream_kind, edge.upstream_id) === sourceKey &&
          lineageNodeKey(edge.downstream_kind, edge.downstream_id) === originKey
        ) {
          edges.delete(id);
        }
      }
      link(sourceNode, mapping, "mapped");
      link(mapping, origin, "wrote");
    } else {
      link(sourceNode, origin, "source");
    }
  }

  // Keep the sources and everything upstream of them.
  const feeders = new Map<string, string[]>();
  for (const edge of edges.values()) {
    const downstream = lineageNodeKey(edge.downstream_kind, edge.downstream_id);
    const list = feeders.get(downstream) ?? [];
    list.push(lineageNodeKey(edge.upstream_kind, edge.upstream_id));
    feeders.set(downstream, list);
  }
  const keep = new Set<string>([originKey]);
  const queue = [...starts];
  while (queue.length > 0) {
    const key = queue.pop() as string;
    if (keep.has(key)) continue;
    keep.add(key);
    queue.push(...(feeders.get(key) ?? []));
  }

  return {
    origin,
    nodes: [...nodes.entries()]
      .filter(([key]) => key !== originKey && keep.has(key))
      .map(([, node]) => node),
    edges: [...edges.values()].filter(
      (edge) =>
        keep.has(lineageNodeKey(edge.upstream_kind, edge.upstream_id)) &&
        keep.has(lineageNodeKey(edge.downstream_kind, edge.downstream_id)) &&
        // Only what flows toward the value: nothing the value's record feeds.
        lineageNodeKey(edge.upstream_kind, edge.upstream_id) !== originKey,
    ),
  };
}
