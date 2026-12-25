import { describe, expect, it } from "vitest";
import {
  canLoadFullProjectionArtifact,
  DEFAULT_NETWORK_NODE_WINDOW,
  edgeWindowForNodeBudget,
  FORCE_RENDER_MAX_NODES,
  GPU_RENDER_MAX_NODES,
  hasUnrenderedProjectionNodes,
  hiddenWindowCounts,
  NETWORK_NODE_WINDOW_OPTIONS,
  nodeWindowOptions,
  nextNodeWindowSize,
} from "./network-window";
import type { GraphMeta, GraphWindowMeta } from "./types";

describe("network node window", () => {
  it("defaults to a concrete window that is one of the offered sizes", () => {
    expect(DEFAULT_NETWORK_NODE_WINDOW).toBe(GPU_RENDER_MAX_NODES);
    expect(NETWORK_NODE_WINDOW_OPTIONS).toContain(DEFAULT_NETWORK_NODE_WINDOW);
  });

  describe("nodeWindowOptions", () => {
    it("offers large windows for the GPU renderer ceiling", () => {
      const options = nodeWindowOptions(GPU_RENDER_MAX_NODES);
      expect(options).toContain(100_000);
      expect(options).toContain(GPU_RENDER_MAX_NODES);
      expect(options).not.toContain(1_000_000);
      expect(options.every((o) => o <= GPU_RENDER_MAX_NODES)).toBe(true);
    });

    it("caps options at the force renderer ceiling so the tab can't lock", () => {
      const options = nodeWindowOptions(FORCE_RENDER_MAX_NODES);
      expect(Math.max(...options)).toBe(FORCE_RENDER_MAX_NODES);
      expect(options).not.toContain(10_000);
    });
  });

  describe("nextNodeWindowSize", () => {
    it("returns the next larger offered window within the ceiling", () => {
      expect(nextNodeWindowSize(500, GPU_RENDER_MAX_NODES)).toBe(1_000);
      expect(nextNodeWindowSize(5_000, GPU_RENDER_MAX_NODES)).toBe(10_000);
    });

    it("returns the next step up even from an off-grid value", () => {
      expect(nextNodeWindowSize(300, GPU_RENDER_MAX_NODES)).toBe(500);
    });

    it("stops at the active renderer's ceiling", () => {
      // Force renderer: can't grow past 5000 even though larger presets exist.
      expect(nextNodeWindowSize(5_000, FORCE_RENDER_MAX_NODES)).toBeNull();
      expect(nextNodeWindowSize(2_000, FORCE_RENDER_MAX_NODES)).toBe(5_000);
    });

    it("stops at the GPU renderer ceiling", () => {
      expect(
        nextNodeWindowSize(GPU_RENDER_MAX_NODES, GPU_RENDER_MAX_NODES),
      ).toBeNull();
    });
  });

  describe("edgeWindowForNodeBudget", () => {
    it("scales the edge budget with the node budget", () => {
      expect(edgeWindowForNodeBudget(500)).toBe(6_000);
    });

    it("floors small node budgets at the minimum edge window", () => {
      expect(edgeWindowForNodeBudget(10)).toBe(1_000);
    });

    it("caps large node budgets at the maximum edge window", () => {
      expect(edgeWindowForNodeBudget(5_000)).toBe(60_000);
      expect(edgeWindowForNodeBudget(1_000_000)).toBe(200_000);
    });
  });

  describe("hiddenWindowCounts", () => {
    const meta = {
      total_entities: 109_285,
      total_relationships: 74_836,
    } as GraphMeta;

    it("reports how many nodes and edges fall outside the window", () => {
      expect(hiddenWindowCounts(meta, 500, 6_000)).toEqual({
        nodes: 108_785,
        edges: 68_836,
      });
    });

    it("never reports negative overflow", () => {
      expect(hiddenWindowCounts(meta, 200_000, 200_000)).toEqual({
        nodes: 0,
        edges: 0,
      });
    });

    it("is zero when there is no meta", () => {
      expect(hiddenWindowCounts(null, 500, 6_000)).toEqual({
        nodes: 0,
        edges: 0,
      });
    });
  });

  describe("full projection artifact action", () => {
    const windowedGraphWindow: GraphWindowMeta = {
      mode: "ranked",
      max_nodes: GPU_RENDER_MAX_NODES,
      max_edges: 200_000,
      has_more_nodes: true,
      has_more_edges: true,
    };
    const windowedFreshProjection = {
      total_entities: 1_250_000,
      total_relationships: 4_000_000,
      graph_projection: { status: "fresh" },
      graph_window: windowedGraphWindow,
    } as GraphMeta;

    it("treats unrendered projection nodes as separate from window options", () => {
      expect(nodeWindowOptions(GPU_RENDER_MAX_NODES)).not.toContain(1_250_000);
      expect(
        hasUnrenderedProjectionNodes(windowedFreshProjection, 100_000),
      ).toBe(true);
    });

    it("offers full binary projection only when a fresh projection can be used", () => {
      expect(
        canLoadFullProjectionArtifact(windowedFreshProjection, 100_000, true),
      ).toBe(true);
      expect(
        canLoadFullProjectionArtifact(windowedFreshProjection, 100_000, false),
      ).toBe(false);
      expect(
        canLoadFullProjectionArtifact(
          {
            ...windowedFreshProjection,
            graph_projection: { status: "stale" },
          } as GraphMeta,
          100_000,
          true,
        ),
      ).toBe(false);
    });

    it("does not offer full projection after all nodes are already loaded", () => {
      const loaded = {
        ...windowedFreshProjection,
        graph_window: {
          ...windowedGraphWindow,
          has_more_nodes: false,
          has_more_edges: false,
        },
      } as GraphMeta;

      expect(canLoadFullProjectionArtifact(loaded, 1_250_000, true)).toBe(
        false,
      );
    });
  });
});
