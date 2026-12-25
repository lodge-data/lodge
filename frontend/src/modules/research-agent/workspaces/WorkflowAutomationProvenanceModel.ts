import type {
  ManagedPipelineAssetLineageEdge,
  ManagedPipelineGraphNode,
} from "@/modules/pipelines/api";

export function nodeAssetLineageLines(
  graphNode: ManagedPipelineGraphNode | null,
  lineageEdges: ManagedPipelineAssetLineageEdge[],
): string[] {
  const outputRefs = new Set(
    outputAssetsFromLastRun(graphNode).flatMap((asset) => {
      const kind = stringValue(asset.asset_kind);
      const id = stringValue(asset.asset_id);
      return kind && id ? [`${kind}:${id}`] : [];
    }),
  );
  if (outputRefs.size === 0) return [];
  return lineageEdges
    .filter(
      (edge) =>
        outputRefs.has(`${edge.upstream_kind}:${edge.upstream_id}`) ||
        outputRefs.has(`${edge.downstream_kind}:${edge.downstream_id}`),
    )
    .slice(0, 3)
    .map(assetLineageLine);
}

function assetLineageLine(edge: ManagedPipelineAssetLineageEdge): string {
  const upstream = readableType(edge.upstream_kind);
  const downstream = readableType(edge.downstream_kind);
  if (edge.edge_type === "derived_from") {
    return `${downstream} is derived from upstream ${upstream}.`;
  }
  if (edge.edge_type === "produces") {
    return `${upstream} produces ${downstream} as a governed workflow output.`;
  }
  return `${downstream} is linked to upstream ${upstream} by ${readableType(edge.edge_type)} lineage.`;
}

function outputAssetsFromLastRun(
  graphNode: ManagedPipelineGraphNode | null,
): Array<Record<string, unknown>> {
  const outputAssets = graphNode?.last_run?.output_assets;
  if (!Array.isArray(outputAssets)) return [];
  return outputAssets.filter(
    (asset): asset is Record<string, unknown> =>
      asset !== null && typeof asset === "object" && !Array.isArray(asset),
  );
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function readableType(value: string): string {
  return value.replace(/_/g, " ");
}
