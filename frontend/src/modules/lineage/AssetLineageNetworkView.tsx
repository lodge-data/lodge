import { IconLoader2 } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { NetworkCanvas } from "@/modules/network-analysis/NetworkCanvas";
import type { GraphResponse } from "@/modules/network-analysis/types";
import { useGraphVisualProps } from "@/modules/network-analysis/useGraphVisualProps";
import { getActiveLocale, useI18n } from "@/lib/i18n";

// This surface displays a bounded window; project totals are deliberately absent.
type PreviewResponse = Pick<GraphResponse, "nodes" | "edges"> & {
  meta: Pick<GraphResponse["meta"], "graph_window" | "graph_projection">;
};

interface AssetLineageNetworkViewProps {
  projectId: string;
  entityId: string;
  hops: number;
}

export function AssetLineageNetworkView({
  projectId,
  entityId,
  hops,
}: AssetLineageNetworkViewProps) {
  const { t: i18nT } = useI18n();
  const { applyVisualProps } = useGraphVisualProps();
  const [graph, setGraph] = useState<PreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [selectedNodeId, setSelectedNodeId] = useState(entityId);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const timeout = window.setTimeout(() => {
      controller.abort();
      setError(i18nT("Network request timed out. Try again."));
    }, 30_000);
    setGraph(null);
    setError(null);
    setSelectedNodeId(entityId);
    const params = new URLSearchParams({
      project_id: projectId,
      center_entity_id: entityId,
      hops: String(hops),
      max_nodes: "500",
      max_edges: "6000",
      include_totals: "false",
    });
    void apiFetch<PreviewResponse>(`/network/graph?${params}`, { signal: controller.signal })
      .then((response) => {
        if (!active || controller.signal.aborted) return;
        if (response.meta.graph_projection?.status !== "fresh") {
          setError(i18nT("Network is being updated. Try again shortly."));
          return;
        }
        setGraph({ ...response, nodes: applyVisualProps(response.nodes, "pagerank", "entity_type") });
      })
      .catch((cause: unknown) => {
        if (active && !controller.signal.aborted) {
          setError(cause instanceof Error ? cause.message : i18nT("Unable to load network."));
        }
      })
      .finally(() => window.clearTimeout(timeout));
    return () => {
      active = false;
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [projectId, entityId, hops, attempt, applyVisualProps, i18nT]);

  if (error) {
    return (
      <div className="flex min-w-0 items-center gap-2 text-sm" role="alert">
        <span className="min-w-0 flex-1 text-destructive">{error}</span>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setAttempt((value) => value + 1)}
        >
          {i18nT("Retry")}
        </Button>
      </div>
    );
  }
  if (!graph) {
    return (
      <div className="text-muted-foreground flex items-center gap-2 text-sm">
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {i18nT("Loading network...")}
      </div>
    );
  }
  const { nodes, edges, meta } = graph;
  return (
    <div className="flex h-[clamp(480px,65dvh,800px)] min-h-[480px] min-w-0 flex-col overflow-hidden rounded-lg border border-border bg-background">
      <div className="flex min-w-0 items-center justify-between gap-2 border-b px-2 py-1 text-xs">
        <span className="min-w-0 truncate" role="status">
          {meta?.graph_window?.has_more_nodes || meta?.graph_window?.has_more_edges
            ? i18nT("Preview: {entities} entities, {relationships} relationships", {
                entities: nodes.length.toLocaleString(getActiveLocale()),
                relationships: edges.length.toLocaleString(getActiveLocale()),
              })
            : i18nT("{entities} entities, {relationships} relationships", {
                entities: nodes.length.toLocaleString(getActiveLocale()),
                relationships: edges.length.toLocaleString(getActiveLocale()),
              })}
        </span>
        <Link
          className="shrink-0 underline underline-offset-2"
          to={`/projects/${projectId}/network`}
        >
          {i18nT("Explore network")}
        </Link>
      </div>
      <div className="min-h-0 flex-1">
        <NetworkCanvas
          showLabels
          nodes={nodes}
          edges={edges}
          highlightedPath={[]}
          selectedNodeId={selectedNodeId}
          onNodeClick={setSelectedNodeId}
          onNodeRightClick={() => undefined}
          onBackgroundClick={() => undefined}
          focusNodeId={entityId}
          shapeMode="entity_type"
          renderer="gpu"
        />
      </div>
    </div>
  );
}
