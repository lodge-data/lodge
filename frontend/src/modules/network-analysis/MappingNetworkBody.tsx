import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { IconX } from "@tabler/icons-react";
import { Group, Panel } from "react-resizable-panels";
import { Button } from "@/components/ui/button";
import { ResizeHandle } from "@/components/ui/resize-handle";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import { CenteredSpinner } from "./CenteredSpinner";
import { EntityDetailPanel } from "./EntityDetailPanel";
import { buildGraphNodeEntityDetail } from "./graphNodeDetail";
import { NetworkCanvas } from "./NetworkCanvas";
import { NetworkFilterPanel } from "./NetworkFilterPanel";
import { NetworkLegend } from "./NetworkLegend";
import { buildLegendEntries } from "./network-shape-utils";
import type { NetworkPaneHandle, NetworkPaneHandleRef } from "./paneHandle";
import { ShapeModeSelect } from "./ShapeModeSelect";
import type { MappingFilters, ShapeMode, SizeMetric } from "./types";
import { usePaneNodeSize } from "./usePaneNodeSize";
import { NodeSizeToggle } from "./NodeSizeToggle";
import { useMappingNetworkData } from "./useMappingNetworkData";
import { useSpotlight } from "./useSpotlight";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface MappingNetworkBodyProps {
  mappingId: string;
  kind: "live" | "publication";
  /** When provided AND this pane is the active one, the filter panel
   *  is teleported to this container instead of rendering inline. The
   *  multi-graph grid uses this to share one sidebar across panes so
   *  only the active pane's filters are visible. */
  filterSlot?: HTMLElement | null;
  /** Shared detail-panel target. When provided, selected mapping
   *  nodes render their properties and incident relationships here. */
  detailSlot?: HTMLElement | null;
  isActive?: boolean;
  /** Imperative handle the parent wires up so agent commands can
   *  drive this pane's filters + shape mode. */
  handleRef?: NetworkPaneHandleRef;
  /** Show the "Size by connections" toggle. App embeds can hide it; the
   *  pane still honours ``node_size`` commands either way. */
  showNodeSizeToggle?: boolean;
  /** Size restored from saved pane state or an app's ``nodeSize``; read on
   *  first render only. Absent means uniform. */
  initialSizeMetric?: SizeMetric | null;
}

/**
 * Standalone mapping viewer. Thinner than
 * ``MappingNetworkWorkspaceInner``: no conversation plumbing (no
 * commandRef / contextRef / pushSnapshot), no publish button — those
 * now live in the workspace wrapper that routes agent commands via
 * ``handleRef``.
 */
export function MappingNetworkBody({
  mappingId,
  kind,
  filterSlot,
  detailSlot,
  isActive = false,
  handleRef,
  showNodeSizeToggle = true,
  initialSizeMetric,
}: MappingNetworkBodyProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { activeProjectId: projectId } = useActiveProject();
  const [filterCollapsed, setFilterCollapsed] = useState(false);
  const [shapeMode, setShapeMode] = useState<ShapeMode>("none");
  const {
    sizeMetric,
    setSizeMetric,
    nodeSize,
    checkSizeCommand,
    applySizeCommand,
    resetSize,
  } = usePaneNodeSize(initialSizeMetric, MAPPING_NODE_SIZES);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [hiddenNodes, setHiddenNodes] = useState<Set<string>>(new Set());
  const [locatorSelectionKey, setLocatorSelectionKey] = useState<string | null>(
    null,
  );
  const { spotlightKeys, toggleSpotlight, clearSpotlight } = useSpotlight();
  const locatorTarget = useLocatorTarget("network_workspace");
  const selectedFromLocatorRef = useRef<string | null>(null);

  const {
    nodes,
    edges,
    mapping,
    facets,
    filters,
    loading,
    error,
    applyFilters,
    resetFilters,
    sizedByColumn,
  } = useMappingNetworkData({ mappingId, kind, sizeMetric });

  const legendEntries = useMemo(() => buildLegendEntries(nodes), [nodes]);
  const selectedDetail = useMemo(() => {
    if (!selectedNodeId) return null;
    return buildGraphNodeEntityDetail(selectedNodeId, nodes, edges);
  }, [selectedNodeId, nodes, edges]);
  const visibleNodes = useMemo(
    () =>
      hiddenNodes.size === 0
        ? nodes
        : nodes.filter((n) => !hiddenNodes.has(n.id)),
    [hiddenNodes, nodes],
  );
  const selectExistingNode = useCallback(
    (id: unknown) => {
      if (typeof id !== "string" && typeof id !== "number") return false;
      const nodeId = String(id);
      if (!nodes.some((n) => n.id === nodeId)) return false;
      setLocatorSelectionKey(null);
      setSelectedNodeId(nodeId);
      return true;
    },
    [nodes],
  );
  const findNodeByQuery = useCallback(
    (query: string) => {
      const needle = query.trim().toLowerCase();
      if (!needle) return null;
      return (
        nodes.find((n) => n.id.toLowerCase() === needle) ??
        nodes.find((n) => n.label.toLowerCase() === needle) ??
        nodes.find((n) => n.label.toLowerCase().includes(needle)) ??
        nodes.find((n) => n.entity_type.toLowerCase().includes(needle)) ??
        nodes.find((n) =>
          Object.values(n.properties ?? {}).some((v) =>
            String(v).toLowerCase().includes(needle),
          ),
        ) ??
        null
      );
    },
    [nodes],
  );

  useEffect(() => {
    if (!locatorTarget) return;
    const nodeId = locatorTarget.node_id;
    if (typeof nodeId !== "string" || !nodeId) return;
    const targetKey = `${mappingId}:${nodeId}`;
    if (selectedFromLocatorRef.current === targetKey) return;
    if (!nodes.some((n) => n.id === nodeId)) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      selectedFromLocatorRef.current = targetKey;
      setLocatorSelectionKey(targetKey);
      setSelectedNodeId(nodeId);
    });
    return () => {
      cancelled = true;
    };
  }, [locatorTarget, mappingId, nodes]);

  const handleNodeClick = useCallback((nodeId: string) => {
    setLocatorSelectionKey(null);
    setSelectedNodeId(nodeId);
  }, []);

  const handleBackgroundClick = useCallback(() => {
    setLocatorSelectionKey(null);
    setSelectedNodeId(null);
  }, []);

  const dismissLocatorSelection = useCallback(() => {
    setLocatorSelectionKey(null);
    setSelectedNodeId(null);
    clearSpotlight();
  }, [clearSpotlight]);

  const handleDetailClose = useCallback(() => {
    setSelectedNodeId(null);
  }, []);

  const handleNavigate = useCallback((id: string) => {
    setSelectedNodeId(id);
  }, []);

  useEffect(() => {
    if (!handleRef) return;
    const handle: NetworkPaneHandle = {
      getState: () => ({
        kind: kind === "publication" ? "publication" : "mapping",
        mapping_id: mappingId,
        mapping_display_name: mapping?.display_name ?? null,
        loading,
        error,
        node_count: nodes.length,
        visible_node_count: visibleNodes.length,
        edge_count: edges.length,
        filters,
        shape_mode: shapeMode,
        node_size: nodeSize,
        selected_node_id: selectedNodeId,
        hidden_node_count: hiddenNodes.size,
      }),
      applyCommand: (cmd) => {
        const sizeRefusal = checkSizeCommand(cmd);
        if (sizeRefusal) return sizeRefusal;
        if (cmd.reset) {
          resetFilters();
          setShapeMode("none");
          resetSize();
          setSelectedNodeId(null);
          setHiddenNodes(new Set());
          clearSpotlight();
          return { ok: true, message: i18nT("Reset mapping pane") };
        }
        if (cmd.clear_selection) {
          setSelectedNodeId(null);
        }
        if (cmd.mapping_filters && typeof cmd.mapping_filters === "object") {
          // Narrow incoming filter keys to the mapping's declared
          // facet catalog. Without this gate, an agent-supplied
          // ``mapping_filters`` blob could put arbitrary column
          // names into the ``?filters=`` query param and exercise
          // the backend filter parser against unknown columns.
          // Defence in depth — the backend validates columns too.
          const allowed = new Set((mapping?.filters ?? []).map((f) => f.col));
          const raw = cmd.mapping_filters as Record<string, unknown>;
          const gated: MappingFilters = {};
          for (const key of Object.keys(raw)) {
            if (allowed.has(key)) {
              gated[key] = raw[key] as MappingFilters[string];
            }
          }
          applyFilters(gated);
        }
        if (cmd.shape_mode === "none" || cmd.shape_mode === "entity_type") {
          setShapeMode(cmd.shape_mode);
        }
        applySizeCommand(cmd);
        if (selectExistingNode(cmd.select_entity_id)) {
          return { ok: true };
        }
        if (typeof cmd.search_query === "string") {
          const found = findNodeByQuery(cmd.search_query);
          if (found) setSelectedNodeId(found.id);
        }
        if (
          typeof cmd.hide_node_id === "string" ||
          typeof cmd.hide_node_id === "number"
        ) {
          const hideId = String(cmd.hide_node_id);
          if (nodes.some((n) => n.id === hideId)) {
            setHiddenNodes((prev) => {
              if (prev.has(hideId)) return prev;
              const next = new Set(prev);
              next.add(hideId);
              return next;
            });
          }
        }
        if (cmd.clear_hidden) {
          setHiddenNodes(new Set());
        }
        if (
          "find_path_from" in cmd ||
          "find_path_to" in cmd ||
          "path_only" in cmd
        ) {
          return {
            ok: false,
            message: i18nT(
              "Path highlighting is only available on ontology panes",
            ),
          };
        }
        return { ok: true };
      },
    };
    handleRef(handle);
    return () => {
      handleRef(null);
    };
    // Handle body closes over current state; re-publish when anything
    // observable changes so callers see fresh values.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    kind,
    mappingId,
    mapping?.display_name,
    loading,
    error,
    nodes.length,
    nodes,
    visibleNodes.length,
    edges.length,
    filters,
    shapeMode,
    nodeSize,
    checkSizeCommand,
    applySizeCommand,
    resetSize,
    selectedNodeId,
    hiddenNodes,
    applyFilters,
    resetFilters,
    selectExistingNode,
    findNodeByQuery,
    clearSpotlight,
  ]);

  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-destructive">
        {i18nRich("Failed to load mapping: {value0}", { value0: error })}
      </div>
    );
  }

  if (loading && nodes.length === 0 && !mapping) {
    return <CenteredSpinner />;
  }

  const filterPanel = (
    <NetworkFilterPanel
      mode="mapping"
      mapping={mapping}
      facets={facets}
      filters={filters}
      collapsed={filterCollapsed}
      onFilterChange={applyFilters}
      onResetFilters={resetFilters}
    />
  );

  // A numeric size_by_col on the mapping sizes the nodes itself, so the
  // connections toggle would do nothing; it appears only when it applies.
  const sizeToggle =
    showNodeSizeToggle && !sizedByColumn ? (
      <NodeSizeToggle
        sizeMetric={sizeMetric}
        onChange={setSizeMetric}
        variant="inline"
      />
    ) : null;

  const detailPanel = (
    <EntityDetailPanel
      entity={selectedDetail}
      projectId={projectId}
      onClose={handleDetailClose}
      onNavigate={handleNavigate}
    />
  );

  // Portal mode: filter lives in a shared sidebar (multi-graph grid).
  // Only the active pane portals; inactive panes render no filter UI.
  if (filterSlot) {
    return (
      <div className="flex h-full flex-col">
        <div className="flex items-center gap-3 border-b border-border bg-card px-3 py-2 text-xs text-muted-foreground">
          <span className="text-sm font-semibold text-foreground">
            {mapping?.display_name ?? i18nT("Network")}
          </span>
          <span>
            {kind === "publication"
              ? i18nT("Published snapshot")
              : i18nT("Live mapping")}
          </span>
          <span>
            {i18nRich("{value0} nodes, {value1} edges", {
              value0: nodes.length,
              value1: edges.length,
            })}
          </span>
          <div className="flex-1" />
          {sizeToggle}
          <ShapeModeSelect
            value={shapeMode}
            onChange={setShapeMode}
            typeLabel={defineSourceText("Category")}
          />
        </div>
        <div className="relative flex-1">
          {isActive && createPortal(filterPanel, filterSlot)}
          {isActive && detailSlot && selectedDetail
            ? createPortal(detailPanel, detailSlot)
            : null}
          {locatorSelectionKey ? (
            <LocatorSelectionBanner onDismiss={dismissLocatorSelection} />
          ) : null}
          {loading && <CenteredSpinner />}
          {!loading && nodes.length === 0 && (
            <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
              {i18nT("No nodes match the current filters.")}
            </div>
          )}
          {!loading && nodes.length > 0 && (
            <>
              <NetworkCanvas
                showLabels
                nodes={nodes}
                edges={edges}
                highlightedPath={EMPTY_PATH}
                hiddenIds={hiddenNodes}
                selectedNodeId={selectedNodeId}
                onNodeClick={handleNodeClick}
                onNodeRightClick={NOOP_NODE_RIGHT_HANDLER}
                onBackgroundClick={handleBackgroundClick}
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
          )}
        </div>
      </div>
    );
  }

  // Inline mode: single-graph layout with the filter panel as its own
  // resizable column.
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 border-b border-border bg-card px-3 py-2 text-xs text-muted-foreground">
        <span className="text-sm font-semibold text-foreground">
          {mapping?.display_name ?? i18nT("Network")}
        </span>
        <span>
          {kind === "publication"
            ? i18nT("Published snapshot")
            : i18nT("Live mapping")}
        </span>
        <span>
          {i18nRich("{value0} nodes, {value1} edges", {
            value0: nodes.length,
            value1: edges.length,
          })}
        </span>
        <div className="flex-1" />
        {sizeToggle}
      </div>

      <Group orientation="horizontal" className="flex-1">
        <Panel
          id="mapping-filters"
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

        <Panel id="mapping-canvas" defaultSize="82%" minSize="30%">
          <div className="relative h-full">
            {locatorSelectionKey ? (
              <LocatorSelectionBanner onDismiss={dismissLocatorSelection} />
            ) : null}
            {loading && <CenteredSpinner />}
            {!loading && nodes.length === 0 && (
              <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                {i18nT("No nodes match the current filters.")}
              </div>
            )}
            {!loading && nodes.length > 0 && (
              <NetworkCanvas
                showLabels
                nodes={nodes}
                edges={edges}
                highlightedPath={EMPTY_PATH}
                hiddenIds={hiddenNodes}
                selectedNodeId={selectedNodeId}
                onNodeClick={handleNodeClick}
                onNodeRightClick={NOOP_NODE_RIGHT_HANDLER}
                onBackgroundClick={handleBackgroundClick}
                shapeMode={shapeMode}
              />
            )}
          </div>
        </Panel>
      </Group>
    </div>
  );
}

/** A mapping's nodes carry a connection count but no graph metrics, so these
 *  are the only sizes it can draw (a numeric size column aside). */
const MAPPING_NODE_SIZES: readonly SizeMetric[] = ["uniform", "degree"];

// Module-scope constants — stable identity across renders so
// NetworkCanvas's React.memo shallow-compare sees the same props and
// the D3 simulation isn't perturbed by parent re-renders.
const EMPTY_PATH: string[] = [];
const NOOP_NODE_RIGHT_HANDLER = () => {};

function LocatorSelectionBanner({ onDismiss }: { onDismiss: () => void }) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="absolute right-3 top-3 z-20 flex max-w-[min(22rem,calc(100%-1.5rem))] items-center gap-2 rounded-md border selection-glass bg-background/95 px-2.5 py-1.5 text-xs backdrop-blur-sm"
      data-testid="network-location-banner"
    >
      <span className="min-w-0 truncate font-medium text-primary">
        {i18nT("Cited node")}
      </span>
      <Button
        type="button"
        size="icon"
        variant="ghost"
        className="h-5 w-5"
        onClick={onDismiss}
        data-testid="network-location-dismiss"
        aria-label={i18nT("Dismiss cited location")}
      >
        <IconX className="h-3 w-3" />
      </Button>
    </div>
  );
}
