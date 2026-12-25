// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { NETWORK_PREPARATION_EVENT } from "@/api/networkPreparation";
import { apiReadScope } from "@/api/readScope";
import { fetchGraphResponse } from "./networkGraphParams";
import { useGraphLoader } from "./useGraphLoader";
import { useNetworkData } from "./useNetworkData";
import type { GraphMeta, GraphNode } from "./types";

const controls = vi.hoisted(() => ({ clearAdmission: vi.fn() }));
vi.mock("./useGraphLoader", () => ({ useGraphLoader: vi.fn(() => ({})) }));
vi.mock("./useGraphSelection", () => ({ useGraphSelection: () => ({ clearAdmissionState: controls.clearAdmission }) }));
vi.mock("./useGraphPathHighlights", () => ({ useGraphPathHighlights: () => ({ highlightedNodeIds: [] }) }));
vi.mock("./compactLocalGraph", () => ({ shouldUseCompactLocalLayout: () => false }));
vi.mock("./networkGraphParams", async (original) => ({
  ...await original<typeof import("./networkGraphParams")>(), fetchGraphResponse: vi.fn(),
}));

it("clears stale graph metadata, paths and tiles while preserving the preparing viewport request", async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  let state!: ReturnType<typeof useNetworkData>;
  function Probe() { state = useNetworkData("p"); return null; }
  const root = createRoot(document.createElement("div"));
  const meta: GraphMeta = { total_entities: 99, total_relationships: 2, returned_nodes: 1,
    returned_edges: 0, communities_detected: 1, type_counts: { secret: 99 }, relationship_type_counts: {} };
  const node: GraphNode = { id: "old", label: "Old admitted record", entity_type: "secret",
    mention_count: 1, source_document_count: 0,
    metrics: { degree: 1, pagerank: 1, betweenness: 0, community: 0 } };
  try {
    await act(async () => root.render(<Probe />));
    const setters = vi.mocked(useGraphLoader).mock.calls.at(-1)![0];
    await act(async () => {
      setters.setNodes([node]); setters.setMeta(meta); setters.setFilterMeta(meta);
      setters.setPathGraph({ nodes: [node], edges: [], meta }); setters.setPathOnly(true);
      setters.setHighlightedPath(["old"]);
    });
    expect(state.meta?.total_entities).toBe(99);
    expect(state.pathOnly).toBe(true);
    let complete!: (value: { nodes: GraphNode[]; edges: []; meta: typeof meta }) => void;
    const result = new Promise<{ nodes: GraphNode[]; edges: []; meta: typeof meta }>(resolve => { complete = resolve; });
    vi.mocked(fetchGraphResponse).mockReturnValueOnce(result);
    let loading!: Promise<void>;
    await act(async () => { loading = state.loadViewport({ minX: 0, minY: 0, maxX: 100, maxY: 100 }); });
    const signal = vi.mocked(fetchGraphResponse).mock.calls.at(-1)![3]!;
    await act(async () => {
      window.dispatchEvent(new CustomEvent(NETWORK_PREPARATION_EVENT, { detail: {
        path: "/network/graph", projectId: "p", scope: apiReadScope(), signal,
        request: { id: "analysis", status: "running" },
      }}));
    });
    expect(signal.aborted).toBe(false);
    expect(state.nodes).toEqual([]);
    expect(state.meta).toBeNull(); expect(state.filterMeta).toBeNull();
    expect(state.pathOnly).toBe(false); expect(state.canShowPathOnly).toBe(false);
    expect(state.highlightedPath).toEqual([]);
    expect(controls.clearAdmission).toHaveBeenCalledTimes(1);
    await act(async () => { complete({ nodes: [], edges: [], meta: { ...meta, total_entities: 0, type_counts: {} } }); await loading; });
    expect(state.meta?.total_entities).toBe(0);
  } finally { await act(async () => root.unmount()); }
});
