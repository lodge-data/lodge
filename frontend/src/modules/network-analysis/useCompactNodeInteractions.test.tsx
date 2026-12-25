/**
 * Click routing for the node summary card.
 *
 * A node click's default result is the summary card at the click point; the
 * detail side panel opens only from the card's "Open details" action or when
 * the panel is already showing an entity (clicks then keep navigating it).
 * These tests pin that routing, including the fallback when no fresh pointer
 * anchor exists (a programmatic caller), which must behave exactly like the
 * pre-card click: select the node into the panel.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { useCompactNodeInteractions } from "./useCompactNodeInteractions";
import { useGeoSearchFocus } from "./geo/useGeoSearchFocus";
import type { SearchResult } from "./types";

vi.mock("@/modules/lineage/useLocatorTarget", () => ({
  useLocatorTarget: () => null,
}));

const NODE_ID = "33333333-3333-3333-3333-333333333333";

type Interactions = ReturnType<typeof useCompactNodeInteractions>;

function buildHarness(options: {
  anchor: { x: number; y: number; at: number } | null;
  detailPanelOpen: boolean;
  searchPickCardAnchor?: () => { x: number; y: number } | null;
  renderedNodeIds?: ReadonlySet<string> | null;
  geographic?: boolean;
  entityTypes?: string[];
  results?: SearchResult[];
}) {
  const selectNode = vi.fn(() => Promise.resolve());
  const loadGraph = vi.fn(() => Promise.resolve());
  const setNodeSummary = vi.fn();
  const setSelectedNodeId = vi.fn();
  const setContextMenu = vi.fn();
  const captured: { current: Interactions | null } = { current: null };
  const search: { pick: ((id: string) => void) | null } = { pick: null };

  function Probe() {
    captured.current = useCompactNodeInteractions({
      pickMode: null,
      projectId: "11111111-1111-1111-1111-111111111111",
      nodes: [],
      renderedNodeIds: options.renderedNodeIds ?? null,
      getNodeById: () => undefined,
      pathSource: null,
      setPathSource: vi.fn(),
      findPath: vi.fn(() => Promise.resolve({ ok: true, message: "" })),
      loadGraph,
      selectNode,
      clearSelection: vi.fn(),
      setContextMenu,
      setSelectedNodeId,
      setSelectedGroupNodeIds: vi.fn(),
      setLassoMode: vi.fn(),
      setLocatorSelectionKey: vi.fn(),
      setNodeSummary,
      lastPointerDownRef: { current: options.anchor },
      detailPanelOpenRef: { current: options.detailPanelOpen },
      searchPickCardAnchor: options.searchPickCardAnchor,
    });
    search.pick = useGeoSearchFocus({
      enabled: options.geographic ?? false,
      graph: null,
      onPick: captured.current.handleSearchPick,
      onFocus: vi.fn(),
      entityTypes: options.entityTypes,
      results: options.results,
    });
    return null;
  }
  renderToStaticMarkup(<Probe />);
  const interactions = captured.current;
  if (!interactions) throw new Error("hook did not render");
  return {
    interactions,
    selectNode,
    loadGraph,
    setNodeSummary,
    setSelectedNodeId,
    setContextMenu,
    search,
  };
}

describe("useCompactNodeInteractions node-click routing", () => {
  it("opens the summary card at a fresh click anchor without the panel", () => {
    const anchor = { x: 240, y: 130, at: performance.now() };
    const harness = buildHarness({ anchor, detailPanelOpen: false });

    harness.interactions.handleNodeClick(NODE_ID);

    expect(harness.setNodeSummary).toHaveBeenCalledWith({
      nodeId: NODE_ID,
      x: 240,
      y: 130,
    });
    expect(harness.setSelectedNodeId).toHaveBeenCalledWith(NODE_ID);
    expect(harness.selectNode).not.toHaveBeenCalled();
  });

  it("keeps navigating the open detail panel instead of stacking a card", () => {
    const anchor = { x: 240, y: 130, at: performance.now() };
    const harness = buildHarness({ anchor, detailPanelOpen: true });

    harness.interactions.handleNodeClick(NODE_ID);

    expect(harness.selectNode).toHaveBeenCalledWith(NODE_ID);
    expect(harness.setNodeSummary).toHaveBeenCalledWith(null);
  });

  it("falls back to the panel path when the anchor is stale", () => {
    const anchor = { x: 240, y: 130, at: performance.now() - 60_000 };
    const harness = buildHarness({ anchor, detailPanelOpen: false });

    harness.interactions.handleNodeClick(NODE_ID);

    expect(harness.selectNode).toHaveBeenCalledWith(NODE_ID);
    expect(harness.setNodeSummary).toHaveBeenCalledWith(null);
  });

  it("closes the summary card whenever the panel path selects", () => {
    const harness = buildHarness({ anchor: null, detailPanelOpen: false });

    harness.interactions.selectOrLoadNode(NODE_ID, "never");

    expect(harness.setNodeSummary).toHaveBeenCalledWith(null);
    expect(harness.selectNode).toHaveBeenCalledWith(NODE_ID);
  });

  it("closes the summary card on background click", () => {
    const anchor = { x: 10, y: 10, at: performance.now() };
    const harness = buildHarness({ anchor, detailPanelOpen: false });

    harness.interactions.handleBackgroundClick();

    expect(harness.setNodeSummary).toHaveBeenCalledWith(null);
  });
});

describe("useCompactNodeInteractions search pick", () => {
  it.each([
    { geographic: true, types: ["natural_hazard"], type: "country", loads: false },
    { geographic: true, types: ["natural_hazard"], type: "natural_hazard", loads: true },
    { geographic: true, types: [], type: "country", loads: true },
    { geographic: true, types: ["natural_hazard"], type: null, loads: true },
    { geographic: false, types: ["natural_hazard"], type: "country", loads: true },
  ])("keeps card selection and loads only a useful focus window: %j", ({ geographic, types, type, loads }) => {
    const harness = buildHarness({
      anchor: null,
      detailPanelOpen: false,
      searchPickCardAnchor: () => ({ x: 400, y: 300 }),
      renderedNodeIds: new Set(),
      geographic,
      entityTypes: types,
      results: type ? [{ id: NODE_ID, canonical_name: "Selected object", entity_type: type, mention_count: 1 }] : [],
    });

    harness.search.pick?.(NODE_ID);

    expect(harness.setNodeSummary).toHaveBeenCalledWith({ nodeId: NODE_ID, x: 400, y: 300 });
    expect(harness.loadGraph).toHaveBeenCalledTimes(loads ? 1 : 0);
  });

  it("opens the summary card where a pane without a panel centres the pick", () => {
    const harness = buildHarness({
      anchor: null,
      detailPanelOpen: false,
      searchPickCardAnchor: () => ({ x: 400, y: 300 }),
      renderedNodeIds: new Set(),
    });

    harness.interactions.handleSearchPick(NODE_ID);

    expect(harness.setNodeSummary).toHaveBeenCalledWith({
      nodeId: NODE_ID,
      x: 400,
      y: 300,
    });
    expect(harness.setSelectedNodeId).toHaveBeenCalledWith(NODE_ID);
    // The card reads its own entity; the panel's read would only be
    // cancelled by the next click.
    expect(harness.selectNode).not.toHaveBeenCalled();
    // A node outside the drawn window still brings its window in.
    expect(harness.loadGraph).toHaveBeenCalledTimes(1);
  });

  it("does not reload a window that already draws the picked node", () => {
    const harness = buildHarness({
      anchor: null,
      detailPanelOpen: false,
      searchPickCardAnchor: () => ({ x: 400, y: 300 }),
      renderedNodeIds: new Set([NODE_ID]),
    });

    harness.interactions.handleSearchPick(NODE_ID);

    expect(harness.loadGraph).not.toHaveBeenCalled();
  });

  it("selects into the side panel where the pane has one", () => {
    const harness = buildHarness({
      anchor: null,
      detailPanelOpen: false,
      searchPickCardAnchor: () => null,
    });

    harness.interactions.handleSearchPick(NODE_ID);

    expect(harness.selectNode).toHaveBeenCalledWith(NODE_ID);
    expect(harness.setNodeSummary).toHaveBeenCalledWith(null);
    expect(harness.setNodeSummary).toHaveBeenCalledTimes(1);
  });
});
