import { lazy, Suspense, useMemo } from "react";
import { NetworkCanvas } from "@/modules/network-analysis/NetworkCanvas";
import { styleEntityNodes } from "@/modules/network-analysis/mapping-visuals";
import type { GraphEdge, GraphNode } from "@/modules/network-analysis/types";
import { useI18n } from "@/lib/i18n";

const LazyPublicGraphExplorer = lazy(() =>
  import("@/modules/public-graph/PublicGraphExplorer").then((module) => ({
    default: module.PublicGraphExplorer,
  })),
);

export interface NetworkEntitiesPayload {
  source_kind: "entities";
  nodes: GraphNode[];
  edges: GraphEdge[];
  stats?: { total_entities?: number; total_relationships?: number };
}

export interface NetworkMappingPayload {
  source_kind: "mapping";
  nodes: GraphNode[];
  edges: GraphEdge[];
  stats?: { total_entities?: number; total_relationships?: number };
}

export function EmbedNetworkBody({
  body,
  contentMode = "snapshot",
  embedToken,
  promotion,
}: {
  body: NetworkEntitiesPayload | NetworkMappingPayload;
  contentMode?: string;
  embedToken?: string | null;
  promotion?: { label: string; url: string } | null;
}) {
  const { t: i18nT } = useI18n();
  if (contentMode === "interactive_network" && embedToken) {
    return (
      <Suspense
        fallback={
          <EmptyNetworkState>
            {i18nT("Loading interactive graph…")}
          </EmptyNetworkState>
        }
      >
        <LazyPublicGraphExplorer token={embedToken} promotion={promotion} />
      </Suspense>
    );
  }
  return <StaticNetworkBody body={body} />;
}

function StaticNetworkBody({
  body,
}: {
  body: NetworkEntitiesPayload | NetworkMappingPayload;
}) {
  const { t: i18nT } = useI18n();
  const styledNodes = useMemo<GraphNode[]>(
    () => styleEntityNodes(body.nodes ?? []),
    [body.nodes],
  );
  const edges = body.edges ?? [];

  if (styledNodes.length === 0) {
    return (
      <EmptyNetworkState>
        {i18nT("This network publication has no nodes.")}
      </EmptyNetworkState>
    );
  }

  return (
    <div className="relative h-full w-full">
      <NetworkCanvas
        showLabels
        nodes={styledNodes}
        edges={edges}
        highlightedPath={[]}
        selectedNodeId={null}
        onNodeClick={() => {}}
        onNodeRightClick={() => {}}
        onBackgroundClick={() => {}}
        shapeMode="none"
      />
      <div className="pointer-events-none absolute bottom-2 left-2 rounded border border-border bg-background/85 px-2 py-1 text-caption text-muted-foreground backdrop-blur">
        {styledNodes.length}{" "}
        {styledNodes.length === 1 ? i18nT("node") : i18nT("nodes")}
        {" · "}
        {edges.length} {edges.length === 1 ? i18nT("edge") : i18nT("edges")}
      </div>
    </div>
  );
}

function EmptyNetworkState({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center px-4 text-center text-xs text-muted-foreground">
      {children}
    </div>
  );
}
