import { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Group, Panel } from "react-resizable-panels";
import { apiFetch, ApiRequestError } from "@/api/client";
import { ResizeHandle } from "@/components/ui/resize-handle";
import { useActiveProject } from "@/hooks/useActiveProject";
import { CenteredSpinner } from "./CenteredSpinner";
import { EntityDetailPanel } from "./EntityDetailPanel";
import { buildGraphNodeEntityDetail } from "./graphNodeDetail";
import { styleEntityNodes } from "./mapping-visuals";
import { withNodeSizes } from "./network-visual-metrics";
import { NetworkCanvas } from "./NetworkCanvas";
import { NetworkFilterPanel } from "./NetworkFilterPanel";
import { NetworkLegend } from "./NetworkLegend";
import { buildLegendEntries, filterEntityPayload } from "./network-shape-utils";
import {
  buildFilterPatch,
  type NetworkPaneHandle,
  type NetworkPaneHandleRef,
} from "./paneHandle";
import { ShapeModeSelect } from "./ShapeModeSelect";
import { DEFAULT_FILTERS } from "./useNetworkData";
import type {
  EntityDetail,
  GraphEdge,
  GraphNode,
  NetworkFilters,
  ShapeMode,
  SizeMetric,
} from "./types";
import { usePaneNodeSize } from "./usePaneNodeSize";
import { NodeSizeToggle } from "./NodeSizeToggle";
import { useSpotlight } from "./useSpotlight";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Frozen-ontology snapshot viewer. Fetches a publication whose payload
 * is an entity-graph (``source_kind === "entities"``), styles the nodes
 * with the same palette as the live ontology pane, and renders them on
 * the shared ``NetworkCanvas``.
 *
 * Filters are applied client-side via ``filterEntityPayload``. Per-node
 * detail comes from the snapshot itself — every entity field used by
 * ``EntityDetailPanel`` (label, properties, mention_count, metrics,
 * relationships) is already baked into the published payload, so
 * clicking a node opens the same right-panel view the live ontology
 * shows without any extra API round trip.
 */
export interface EntityPublicationDetail {
  id: string;
  label: string;
  source_id: string | null;
  source_name_at_publish: string;
  payload: {
    source_kind?: string;
    nodes: GraphNode[];
    edges: GraphEdge[];
    stats?: {
      total_entities: number;
      total_relationships: number;
      returned_nodes: number;
      returned_edges: number;
      communities_detected: number;
    };
  };
}

interface EntityPublicationBodyProps {
  publicationId: string;
  /** Shared sidebar slot in the multi-graph grid. Only the active
   *  pane portals its filter panel here. */
  filterSlot?: HTMLElement | null;
  /** Shared right-panel slot in the multi-graph grid. Only the active
   *  pane portals its entity-detail card here. */
  detailSlot?: HTMLElement | null;
  isActive?: boolean;
  handleRef?: NetworkPaneHandleRef;
  /** Show the "Size by connections" toggle. App embeds can hide it; the
   *  pane still honours ``node_size`` commands either way. */
  showNodeSizeToggle?: boolean;
  /** Size restored from saved pane state or an app's ``nodeSize``; read on
   *  first render only. Absent means uniform. */
  initialSizeMetric?: SizeMetric | null;
  /** Pre-fetched publication detail. The legacy-state pane router
   *  has to fetch ``/publications/{id}`` to discover ``source_kind``;
   *  passing the detail down here lets us reuse that fetch instead of
   *  paying a second round trip for the same JSONB payload (which can
   *  reach 50 MB per snapshot). */
  initialDetail?: EntityPublicationDetail;
}

export function EntityPublicationBody({
  publicationId,
  filterSlot,
  detailSlot,
  isActive = false,
  handleRef,
  initialDetail,
  showNodeSizeToggle = true,
  initialSizeMetric,
}: EntityPublicationBodyProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { activeProjectId: projectId } = useActiveProject();
  const [detail, setDetail] = useState<EntityPublicationDetail | null>(
    initialDetail ?? null,
  );
  const [loading, setLoading] = useState<boolean>(initialDetail == null);
  const [error, setError] = useState<string | null>(null);
  const [shapeMode, setShapeMode] = useState<ShapeMode>("none");
  const {
    sizeMetric,
    setSizeMetric,
    nodeSize,
    checkSizeCommand,
    applySizeCommand,
    resetSize,
  } = usePaneNodeSize(initialSizeMetric);
  const [filters, setFilters] = useState<NetworkFilters>(DEFAULT_FILTERS);
  const [filterCollapsed, setFilterCollapsed] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const { spotlightKeys, toggleSpotlight, clearSpotlight } = useSpotlight();

  useEffect(() => {
    if (initialDetail) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setLoading(true);
      setError(null);
    });
    apiFetch<EntityPublicationDetail>(`/publications/${publicationId}`)
      .then((d) => {
        if (cancelled) return;
        setDetail(d);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const msg =
          err instanceof ApiRequestError
            ? (err.detail ?? err.message)
            : err instanceof Error
              ? err.message
              : "Failed to load publication";
        setError(msg);
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [publicationId, initialDetail]);

  // Colour nodes ONCE per payload — colour depends only on the raw snapshot,
  // not on the filter state. Filtering narrows from this styled set so
  // colours stay stable as the user toggles types. Size is a second, cheaper
  // pass so the size toggle only re-scales ``val``.
  const styledAll = useMemo<GraphNode[]>(() => {
    if (!detail) return [];
    return styleEntityNodes(detail.payload.nodes ?? []);
  }, [detail]);
  const sizedAll = useMemo(
    () => withNodeSizes(styledAll, sizeMetric),
    [styledAll, sizeMetric],
  );

  const allEdges = useMemo<GraphEdge[]>(
    () => detail?.payload.edges ?? [],
    [detail],
  );

  const { nodes, edges, meta } = useMemo(() => {
    if (!detail) {
      return {
        nodes: [] as GraphNode[],
        edges: [] as GraphEdge[],
        meta: null as null | ReturnType<typeof filterEntityPayload>["meta"],
      };
    }
    const result = filterEntityPayload(sizedAll, allEdges, filters);
    return { nodes: result.nodes, edges: result.edges, meta: result.meta };
  }, [detail, sizedAll, allEdges, filters]);

  const legendEntries = useMemo(() => buildLegendEntries(nodes), [nodes]);

  // Stable Record<entity_type, color> for the filter panel's type
  // chips. Reads from the styled set so colors match the canvas.
  const typeColorMap = useMemo<Record<string, string>>(() => {
    const out: Record<string, string> = {};
    for (const n of styledAll) {
      if (!out[n.entity_type] && n.color) out[n.entity_type] = n.color;
    }
    return out;
  }, [styledAll]);

  // Build the detail panel's payload from the unfiltered snapshot —
  // the user might select a node, then narrow the visible set, then
  // expect the open detail panel to keep showing what they clicked.
  // Using ``styledAll`` (not the filtered ``nodes``) preserves that.
  const selectedDetail = useMemo<EntityDetail | null>(() => {
    if (!selectedNodeId) return null;
    return buildGraphNodeEntityDetail(selectedNodeId, styledAll, allEdges);
  }, [selectedNodeId, styledAll, allEdges]);

  const handleFilterChange = useCallback((patch: Partial<NetworkFilters>) => {
    setFilters((prev) => ({ ...prev, ...patch }));
  }, []);

  const handleNodeClick = useCallback((id: string) => {
    setSelectedNodeId(id);
  }, []);

  const handleBackgroundClick = useCallback(() => {
    setSelectedNodeId(null);
  }, []);

  const handleDetailClose = useCallback(() => {
    setSelectedNodeId(null);
  }, []);

  const handleExploreAround = useCallback((entityId: string) => {
    setFilters((prev) => ({ ...prev, center_entity_ids: [entityId], hops: 1 }));
  }, []);

  const handleNavigate = useCallback((id: string) => {
    setSelectedNodeId(id);
  }, []);

  useEffect(() => {
    if (!handleRef) return;
    const handle: NetworkPaneHandle = {
      getState: () => ({
        kind: "publication",
        source_kind: "entities",
        publication_id: publicationId,
        publication_label: detail?.label ?? null,
        loading,
        error,
        node_count: nodes.length,
        edge_count: edges.length,
        filters,
        shape_mode: shapeMode,
        node_size: nodeSize,
        selected_node_id: selectedNodeId,
      }),
      applyCommand: (cmd) => {
        const sizeRefusal = checkSizeCommand(cmd);
        if (sizeRefusal) return sizeRefusal;
        if (cmd.reset) {
          setFilters(DEFAULT_FILTERS);
          setShapeMode("none");
          resetSize();
          setSelectedNodeId(null);
          clearSpotlight();
          return;
        }
        const patch = buildFilterPatch(cmd);
        if (patch) setFilters((prev) => ({ ...prev, ...patch }));
        if (cmd.shape_mode === "none" || cmd.shape_mode === "entity_type") {
          setShapeMode(cmd.shape_mode);
        }
        applySizeCommand(cmd);
      },
    };
    handleRef(handle);
    return () => {
      handleRef(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    publicationId,
    detail?.label,
    loading,
    error,
    nodes.length,
    edges.length,
    filters,
    shapeMode,
    nodeSize,
    checkSizeCommand,
    applySizeCommand,
    resetSize,
    selectedNodeId,
    clearSpotlight,
  ]);

  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-destructive">
        {i18nRich("Failed to load publication: {value0}", { value0: error })}
      </div>
    );
  }

  if (loading && !detail) {
    return <CenteredSpinner />;
  }

  const filterPanel = (
    <NetworkFilterPanel
      mode="entities"
      meta={meta}
      filters={filters}
      typeColorMap={typeColorMap}
      collapsed={filterCollapsed}
      projectId={projectId}
      onFilterChange={handleFilterChange}
    />
  );

  const detailPanel = (
    <EntityDetailPanel
      entity={selectedDetail}
      projectId={projectId}
      onClose={handleDetailClose}
      onExploreAround={handleExploreAround}
      onNavigate={handleNavigate}
    />
  );

  const header = (
    <div className="flex items-center gap-3 border-b border-border bg-card px-3 py-2 text-xs text-muted-foreground">
      {i18nRich(
        "<tag0> {value0} </tag0> <tag1>{value1}</tag1> <tag2> {value2} of {value3} nodes, {value4} of {value5} edges</tag2>",
        {
          value0: detail?.label ?? i18nT("Ontology snapshot"),
          tag0: (chunks) => (
            <span className="text-sm font-semibold text-foreground">
              {chunks}
            </span>
          ),
          value1: i18nT("Published snapshot"),
          tag1: (chunks) => <span>{chunks}</span>,
          value2: nodes.length,
          value3: meta?.total_entities ?? 0,
          value4: edges.length,
          value5: meta?.total_relationships ?? 0,
          tag2: (chunks) => <span>{chunks}</span>,
        },
      )}
      <div className="flex-1" />
      {showNodeSizeToggle ? (
        <NodeSizeToggle
          sizeMetric={sizeMetric}
          onChange={setSizeMetric}
          variant="inline"
        />
      ) : null}
      <ShapeModeSelect
        value={shapeMode}
        onChange={setShapeMode}
        typeLabel={defineSourceText("Entity type")}
      />
    </div>
  );

  const canvasArea =
    nodes.length > 0 ? (
      <>
        <NetworkCanvas
          showLabels
          nodes={nodes}
          edges={edges}
          highlightedPath={EMPTY_PATH}
          selectedNodeId={selectedNodeId}
          onNodeClick={handleNodeClick}
          onNodeRightClick={NOOP_NODE_RIGHT_HANDLER}
          onBackgroundClick={handleBackgroundClick}
          focusNodeId={null}
          spotlightKeys={spotlightKeys}
          shapeMode={shapeMode}
        />
        <NetworkLegend
          entries={legendEntries}
          shapeMode={shapeMode}
          spotlightKeys={spotlightKeys}
          onToggleSpotlight={toggleSpotlight}
          onClearSpotlight={clearSpotlight}
        />
      </>
    ) : (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("No nodes match the current filters.")}
      </div>
    );

  // Multi-graph grid mode: filter panel + detail panel teleport into
  // the shared sidebar slots. Only the active pane portals so inactive
  // panes don't compete for the same DOM target.
  if (filterSlot) {
    return (
      <div className="flex h-full flex-col">
        {header}
        <div className="relative flex-1">
          {isActive && createPortal(filterPanel, filterSlot)}
          {isActive && detailSlot && selectedDetail
            ? createPortal(detailPanel, detailSlot)
            : null}
          {canvasArea}
        </div>
      </div>
    );
  }

  // Single-graph layout: filter panel + detail panel as their own
  // resizable columns, mirroring the live ontology view.
  return (
    <div className="flex h-full flex-col">
      {header}
      <Group orientation="horizontal" className="flex-1">
        <Panel
          id="entity-pub-filters"
          defaultSize="18%"
          minSize="3%"
          maxSize="30%"
          collapsible
          collapsedSize="3%"
          onResize={(size) => {
            const next = size.asPercentage <= 3;
            setFilterCollapsed((prev) => (prev === next ? prev : next));
          }}
        >
          {filterPanel}
        </Panel>
        <ResizeHandle />
        <Panel id="entity-pub-canvas" defaultSize="64%" minSize="30%">
          <div className="relative h-full">{canvasArea}</div>
        </Panel>
        <ResizeHandle />
        <Panel
          id="entity-pub-detail"
          defaultSize="18%"
          minSize="0%"
          maxSize="40%"
          collapsible
          collapsedSize="0%"
        >
          {selectedDetail ? (
            detailPanel
          ) : (
            <div className="flex h-full items-center justify-center p-3 text-center text-xs text-muted-foreground">
              {i18nT("Click a node to see its details.")}
            </div>
          )}
        </Panel>
      </Group>
    </div>
  );
}

const EMPTY_PATH: string[] = [];
const NOOP_NODE_RIGHT_HANDLER = () => {};
