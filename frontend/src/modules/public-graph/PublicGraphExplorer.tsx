import { usePublicGraphTypePages } from "./usePublicGraphTypePages";
import { useNetworkPreparationReset } from "@/modules/network-analysis/useNetworkPreparationReset";
import {
  IconArrowsMaximize,
  IconChevronLeft,
  IconExternalLink,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BASE_URL } from "@/api/client";
import { Button } from "@/components/ui/button";
import { MultiSelectPopover } from "@/components/ui/multi-select-popover";
import { formatNumber } from "@/lib/format";
import { GraphSearchOverlay } from "@/modules/network-analysis/GraphSearchOverlay";
import { HeaderIconButton } from "@/modules/network-analysis/HeaderIconButton";
import { styleEntityNodes } from "@/modules/network-analysis/mapping-visuals";
import { withNodeSizes } from "@/modules/network-analysis/network-visual-metrics";
import { NodeSizeToggle } from "@/modules/network-analysis/NodeSizeToggle";
import { NetworkCanvas } from "@/modules/network-analysis/NetworkCanvas";
import { NetworkLegend } from "@/modules/network-analysis/NetworkLegend";
import { buildLegendEntries } from "@/modules/network-analysis/network-shape-utils";
import type { PackedNetworkBinaryGraph } from "@/modules/network-analysis/network-binary-format";
import {
  COLOR_SELECTION_ENTITY_TYPE,
  DEFAULT_SIZE_METRIC,
  type GraphResponse,
  type SearchResult,
  type SizeMetric,
} from "@/modules/network-analysis/types";
import { useSpotlight } from "@/modules/network-analysis/useSpotlight";
import { CompactSelect, PublicNodeInspector } from "./PublicGraphChrome";
import { readPublicGraph } from "./publicGraphRead";
import { NetworkAnalysisProgress } from "@/modules/network-analysis/NetworkAnalysisProgress";
import { fetchPublicBinaryGraph } from "./publicGraphBinary";
import { PublicGraphHeaderLinks } from "./PublicGraphHeaderLinks";
import {
  EMPTY_PUBLIC_GRAPH as EMPTY_GRAPH,
  publicBinaryLegendEntries,
  countOptions,
  publicGraphNodeById,
} from "./publicGraphNodes";
import { usePublicGraphTelemetry } from "./usePublicGraphTelemetry";
import { usePublicNodeConnections } from "./usePublicNodeConnections";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface PublicGraphExplorerProps {
  token: string;
  promotion?: { label: string; url: string } | null;
}


export function PublicGraphExplorer({
  token,
  promotion = null,
}: PublicGraphExplorerProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [graph, setGraph] = useState<GraphResponse>(EMPTY_GRAPH);
  // Uniform by default, like every Lodge network view; the viewer opts in.
  const [sizeMetric, setSizeMetric] = useState<SizeMetric>(DEFAULT_SIZE_METRIC);
  const [binaryGraph, setBinaryGraph] =
    useState<PackedNetworkBinaryGraph | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [entityTypes, setEntityTypes] = useState<string[]>([]);
  const [relationshipTypes, setRelationshipTypes] = useState<string[]>([]);
  const [hops, setHops] = useState(1);
  const [fitToken, setFitToken] = useState(0);
  const requestRef = useRef<AbortController | null>(null);
  const searchRef = useRef<AbortController | null>(null);
  const typeColorsRef = useRef(new Map<string, string>());
  const lastSearchRef = useRef({ queryLength: 0, resultCount: 0 });
  const { spotlightKeys, toggleSpotlight, clearSpotlight } = useSpotlight();
  const track = usePublicGraphTelemetry(token);
  const connectionState = usePublicNodeConnections(token, selectedNodeId);

  const loadGraph = useCallback(
    async (center?: string | null) => {
      requestRef.current?.abort();
      const controller = new AbortController();
      requestRef.current = controller;
      setLoading(true);
      setError(null);
      const unfiltered =
        !center && entityTypes.length === 0 && relationshipTypes.length === 0;
      if (unfiltered) {
        const started = performance.now();
        try {
          const overview = await fetchPublicBinaryGraph(
            token,
            "overview",
            controller.signal,
          );
          setBinaryGraph(overview);
          setGraph({ ...EMPTY_GRAPH, meta: overview.meta });
          setFitToken((value) => value + 1);
          setLoading(false);
          const full = await fetchPublicBinaryGraph(
            token,
            "full",
            controller.signal,
          );
          setBinaryGraph(full);
          setGraph({ ...EMPTY_GRAPH, meta: full.meta });
          track("graph_loaded", {
            latency_ms: Math.round(performance.now() - started),
            returned_nodes: full.nodeCount,
            returned_edges: full.edgeCount,
            total_nodes: full.meta.total_entities,
            total_edges: full.meta.total_relationships,
            centered: false,
            hops,
          });
          return;
        } catch (cause) {
          if (cause instanceof Error && cause.name === "AbortError") return;
          const message =
            cause instanceof Error
              ? cause.message
              : defineSourceText("This public graph is unavailable.");
          setError(message);
          track("error", { stage: "graph_load", status: "failed" });
          return;
        } finally {
          if (requestRef.current === controller) setLoading(false);
        }
      }
      const params = new URLSearchParams({
        max_nodes: center ? "1200" : "750",
        max_edges: center ? "8000" : "4000",
        hops: String(hops),
      });
      entityTypes.forEach((value) => params.append("entity_types", value));
      relationshipTypes.forEach((value) =>
        params.append("relationship_types", value),
      );
      if (center) params.set("center", center);
      const started = performance.now();
      try {
        const next = await readPublicGraph(token, params, controller.signal);
        setBinaryGraph(null);
        setGraph(next);
        const windowMeta = next.meta.graph_window as
          | (GraphResponse["meta"]["graph_window"] & {
              center_node_id?: string | null;
            })
          | undefined;
        const nextCenter = windowMeta?.center_node_id ?? null;
        setSelectedNodeId(nextCenter);
        setFitToken((value) => value + 1);
        track("graph_loaded", {
          latency_ms: Math.round(performance.now() - started),
          returned_nodes: next.meta.returned_nodes,
          returned_edges: next.meta.returned_edges,
          total_nodes: next.meta.total_entities,
          total_edges: next.meta.total_relationships,
          centered: Boolean(center),
          hops,
        });
        if (center) {
          const node = next.nodes.find((item) => item.id === nextCenter);
          track("neighborhood_opened", {
            entity_type: node?.entity_type,
            hops,
            returned_nodes: next.meta.returned_nodes,
            returned_edges: next.meta.returned_edges,
          });
        }
      } catch (cause) {
        if (cause instanceof Error && cause.name === "AbortError") return;
        const message =
          cause instanceof Error
            ? cause.message
            : defineSourceText("This public graph is unavailable.");
        setError(message);
        track("error", { stage: "graph_load", status: "failed" });
      } finally {
        if (requestRef.current === controller) setLoading(false);
      }
    },
    [entityTypes, relationshipTypes, hops, token, track],
  );

  useEffect(() => {
    track("viewer_loaded");
    void loadGraph(null);
    return () => requestRef.current?.abort();
    // First load is deliberately once; filter effects below own reloads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const filtersMounted = useRef(false);
  useEffect(() => {
    if (!filtersMounted.current) {
      filtersMounted.current = true;
      return;
    }
    track("filter_changed", {
      entity_types: entityTypes,
      relationship_types: relationshipTypes,
      min_mention_count: 1,
    });
    void loadGraph(null);
  }, [entityTypes, relationshipTypes, loadGraph, track]);

  const search = useCallback(
    async (query: string) => {
      searchRef.current?.abort();
      if (query.trim().length < 2) {
        setSearchResults([]);
        return;
      }
      const controller = new AbortController();
      searchRef.current = controller;
      try {
        const response = await fetch(
          `${BASE_URL}/embeds/${encodeURIComponent(token)}/graph/search`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ q: query.trim() }),
            signal: controller.signal,
          },
        );
        if (!response.ok) throw new Error(defineSourceText("search failed"));
        const body = (await response.json()) as { results: SearchResult[] };
        setSearchResults(body.results);
        lastSearchRef.current = {
          queryLength: query.trim().length,
          resultCount: body.results.length,
        };
        track("search", {
          query_length: query.trim().length,
          result_count: body.results.length,
          picked: false,
        });
      } catch (cause) {
        if (!(cause instanceof Error && cause.name === "AbortError")) {
          setSearchResults([]);
          track("error", { stage: "search", status: "failed" });
        }
      }
    },
    [token, track],
  );

  const selectNode = useCallback(
    (nodeId: string) => {
      setSelectedNodeId(nodeId);
      const node = publicGraphNodeById(graph.nodes, binaryGraph, nodeId);
      track("node_selected", {
        entity_type: node?.entity_type,
        degree: node?.metrics.degree,
      });
    },
    [binaryGraph, graph.nodes, track],
  );

  const pickSearchResult = useCallback(
    (nodeId: string) => {
      track("search", {
        query_length: lastSearchRef.current.queryLength,
        result_count: lastSearchRef.current.resultCount,
        picked: true,
      });
      if (binaryGraph?.interactionReady) {
        setSelectedNodeId(nodeId);
      } else {
        void loadGraph(nodeId);
      }
    },
    [binaryGraph, loadGraph, track],
  );

  const resetPreparing = useCallback(() => {
    setGraph(EMPTY_GRAPH);
    setBinaryGraph(null);
    setSelectedNodeId(null);
  }, []);
  useNetworkPreparationReset(`embed:${encodeURIComponent(token)}`, resetPreparing);

  const styledNodes = useMemo(
    () =>
      styleEntityNodes(graph.nodes, {
        typeColors: typeColorsRef.current,
      }),
    [graph.nodes],
  );
  const nodes = useMemo(
    () => withNodeSizes(styledNodes, sizeMetric),
    [styledNodes, sizeMetric],
  );
  const selectedNode = useMemo(
    () =>
      selectedNodeId
        ? (publicGraphNodeById(nodes, binaryGraph, selectedNodeId) ?? null)
        : null,
    [binaryGraph, nodes, selectedNodeId],
  );
  const legendEntries = useMemo(
    () =>
      nodes.length > 0
        ? buildLegendEntries(nodes)
        : publicBinaryLegendEntries(binaryGraph),
    [binaryGraph, nodes],
  );
  const entityFacets = usePublicGraphTypePages(token, graph.meta, "entity");
  const relationshipFacets = usePublicGraphTypePages(token, graph.meta, "relationship");
  const entityOptions = useMemo(() => countOptions(entityFacets.items), [entityFacets.items]);
  const relationshipOptions = useMemo(() => countOptions(relationshipFacets.items), [relationshipFacets.items]);

  return (
    <div className="relative flex h-full min-h-0 flex-col overflow-hidden bg-[#04050c] text-zinc-100">
      <NetworkAnalysisProgress projectId={`embed:${encodeURIComponent(token)}`} />
      <div className="flex h-9 shrink-0 items-center gap-1 overflow-x-auto border-b border-white/10 bg-zinc-950 px-2">
        <MultiSelectPopover
          options={entityOptions}
          selected={entityTypes}
          onChange={setEntityTypes}
          allLabel={defineSourceText("All entities")}
          ariaLabel={defineSourceText("Entity types")}
          onLoadMore={entityFacets.loadMore}
          loadingMore={entityFacets.loading}
          moreLabel={entityFacets.error ? i18nT("Retry loading types") : i18nT("Load more ({shown}/{total})", { shown: entityOptions.length, total: entityFacets.total })}
          triggerClassName="h-7 w-40 flex-none border-white/15 bg-zinc-900 text-caption text-zinc-200"
        />
        <MultiSelectPopover
          options={relationshipOptions}
          selected={relationshipTypes}
          onChange={setRelationshipTypes}
          allLabel={defineSourceText("All relationships")}
          ariaLabel={defineSourceText("Relationship types")}
          onLoadMore={relationshipFacets.loadMore}
          loadingMore={relationshipFacets.loading}
          moreLabel={relationshipFacets.error ? i18nT("Retry loading types") : i18nT("Load more ({shown}/{total})", { shown: relationshipOptions.length, total: relationshipFacets.total })}
          triggerClassName="h-7 w-44 flex-none border-white/15 bg-zinc-900 text-caption text-zinc-200"
        />
        <CompactSelect
          label={defineSourceText("Neighborhood depth")}
          value={String(hops)}
          onChange={(value) => {
            setHops(Number(value));
            track("view_changed", { action: `depth_${value}` });
          }}
          options={[
            ["1", defineSourceText("1 step")],
            ["2", defineSourceText("2 steps")],
            ["3", defineSourceText("3 steps")],
          ]}
        />
        <NodeSizeToggle
          sizeMetric={sizeMetric}
          variant="dark-header"
          onChange={(next) => {
            setSizeMetric(next);
            track("view_changed", {
              action: next === "uniform" ? "size_uniform" : "size_by_connections",
            });
          }}
        />
        <div className="ml-auto flex items-center gap-0.5">
          <PublicGraphHeaderLinks
            promotion={promotion}
            onPromotionClick={() =>
              track("cta_clicked", { target: "promotion" })
            }
            onCommunityClick={() =>
              track("cta_clicked", { target: "community" })
            }
          />
          {graph.meta.graph_window?.mode === "focus" && (
            <HeaderIconButton
              label={defineSourceText("Back to full network")}
              onClick={() => {
                track("view_changed", { action: "back_to_network" });
                void loadGraph(null);
              }}
            >
              <IconChevronLeft size={15} />
            </HeaderIconButton>
          )}
          <HeaderIconButton
            label={defineSourceText("Fit graph to view")}
            onClick={() => {
              track("view_changed", { action: "fit" });
              setFitToken((value) => value + 1);
            }}
          >
            <IconArrowsMaximize size={15} />
          </HeaderIconButton>
          <HeaderIconButton
            label={defineSourceText("Refresh graph")}
            onClick={() => {
              track("view_changed", { action: "refresh" });
              void loadGraph(null);
            }}
          >
            <IconRefresh size={15} />
          </HeaderIconButton>
        </div>
      </div>

      <div className="relative min-h-0 flex-1">
        <NetworkCanvas
          showLabels
          nodes={nodes}
          edges={graph.edges}
          binaryGraph={binaryGraph}
          sizeMetric={sizeMetric}
          colorSelection={COLOR_SELECTION_ENTITY_TYPE}
          highlightedPath={[]}
          selectedNodeId={selectedNodeId}
          selectedNodeLabel={selectedNode?.label}
          onNodeClick={selectNode}
          onNodeRightClick={() => undefined}
          onBackgroundClick={() => setSelectedNodeId(null)}
          spotlightKeys={spotlightKeys}
          renderer="gpu"
          shapeMode="none"
          fitToken={fitToken}
        />
        <NetworkLegend
          entries={legendEntries}
          shapeMode="none"
          spotlightKeys={spotlightKeys}
          onToggleSpotlight={toggleSpotlight}
          onClearSpotlight={clearSpotlight}
        />
        <GraphSearchOverlay
          results={searchResults}
          onSearch={(query) => void search(query)}
          onPick={pickSearchResult}
          pathSource={null}
          onPickPathTarget={() => undefined}
          onCancelPath={() => undefined}
        />
        {loading && (
          <div className="absolute inset-0 z-30 flex items-center justify-center bg-black/35">
            <div className="flex items-center gap-2 rounded border border-white/10 bg-zinc-950 px-3 py-2 text-xs">
              <IconLoader2 size={15} className="animate-spin" />
              {i18nT("Loading network")}
            </div>
          </div>
        )}
        {error && (
          <div className="absolute left-1/2 top-1/2 z-30 w-72 -translate-x-1/2 -translate-y-1/2 border border-red-400/30 bg-zinc-950 p-3 text-center text-xs">
            <p>{error}</p>
            <Button
              size="sm"
              variant="outline"
              className="mt-3"
              onClick={() => void loadGraph(null)}
            >
              {i18nT("Try again")}
            </Button>
          </div>
        )}
        {selectedNode && (
          <PublicNodeInspector
            node={selectedNode}
            connections={connectionState.connections}
            connectionsLoading={connectionState.loading}
            connectionsError={connectionState.error}
            connectionsHaveMore={connectionState.hasMore}
            onSelectConnection={selectNode}
            onExpand={() => void loadGraph(selectedNode.id)}
            onClose={() => setSelectedNodeId(null)}
          />
        )}
        <div className="pointer-events-none absolute bottom-2 left-2 border border-white/10 bg-zinc-950/90 px-2 py-1 text-caption text-zinc-400 backdrop-blur">
          {i18nRich("{value0} entities loaded · {value1} relationships", {
            value0: formatNumber(
              binaryGraph?.nodeCount ?? graph.meta.returned_nodes,
            ),
            value1: formatNumber(
              binaryGraph?.edgeCount ?? graph.meta.returned_edges,
            ),
          })}
        </div>
        <a
          href="https://lodgelabs.ai"
          target="_blank"
          rel="noreferrer"
          onClick={() => track("cta_clicked", { target: "joinlodge" })}
          className="absolute bottom-2 right-2 z-10 flex items-center gap-1 border border-white/10 bg-zinc-950/90 px-2 py-1 text-caption text-zinc-300 backdrop-blur hover:border-cyan-400/50 hover:text-white"
        >
          {i18nRich("Map your network")}
          <IconExternalLink size={11} />
        </a>
      </div>
    </div>
  );
}
