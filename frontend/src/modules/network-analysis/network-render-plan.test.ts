import { describe, expect, it } from "vitest";
import {
  frozenSimulationProps,
  resolveNetworkRenderPlan,
  supplementalEdgeVisible,
} from "./network-render-plan";

describe("resolveNetworkRenderPlan", () => {
  it("routes a packed (binary) projection to the GPU canvas when WebGL works", () => {
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: true,
        hasBinaryGraph: true,
        nodeCount: 15000,
        gpuCapable: false,
      }),
    ).toBe("binary-gpu");
  });

  it("degrades a packed projection to the canvas-2d force renderer when WebGL is off", () => {
    // The operator's 15k-node graph: no black canvas, no message -- it renders.
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: false,
        hasBinaryGraph: true,
        nodeCount: 15000,
        gpuCapable: false,
      }),
    ).toBe("force-static");
  });

  it("degrades a positioned GPU graph to force-static when WebGL is off", () => {
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: false,
        hasBinaryGraph: false,
        nodeCount: 400,
        gpuCapable: true,
      }),
    ).toBe("force-static");
  });

  it("keeps the GPU renderer choices intact when WebGL works", () => {
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: true,
        hasBinaryGraph: false,
        nodeCount: 400,
        gpuCapable: true,
      }),
    ).toBe("gpu");
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: true,
        hasBinaryGraph: false,
        nodeCount: 5000,
        gpuCapable: true,
      }),
    ).toBe("binary-gpu");
  });

  it("leaves an already-WebGL-free force graph on the force renderer", () => {
    // Not a deck.gl target (no positions / shape mode) => WebGL is irrelevant.
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: false,
        hasBinaryGraph: false,
        nodeCount: 200,
        gpuCapable: false,
      }),
    ).toBe("force");
    expect(
      resolveNetworkRenderPlan({
        webglAvailable: true,
        hasBinaryGraph: false,
        nodeCount: 200,
        gpuCapable: false,
      }),
    ).toBe("force");
  });
});

describe("frozenSimulationProps", () => {
  it("freezes the simulation (0 ticks) for the static WebGL-off layout", () => {
    expect(frozenSimulationProps(true)).toEqual({
      warmupTicks: 0,
      cooldownTicks: 0,
    });
  });

  it("runs the live layout for the normal force renderer", () => {
    expect(frozenSimulationProps(false)).toEqual({
      warmupTicks: 300,
      cooldownTicks: 100,
    });
  });
});

describe("supplementalEdgeVisible", () => {
  // A 100x100 viewport centered at the origin.
  const padded = { minX: -50, maxX: 50, minY: -50, maxY: 50 };
  const maxLenSq = 120 * 120; // ~1.2 viewport-widths, the fit-view length cap

  it("draws an edge from an on-screen node to a far off-screen node when zoomed in", () => {
    // Source (0,0) is centered; target (500,500) is way off screen and the span is
    // far longer than the length cap. The old midpoint+length policy dropped this,
    // which is exactly the severed-neighbor bug. One-endpoint mode keeps it.
    expect(
      supplementalEdgeVisible(0, 0, 500, 500, padded, true, maxLenSq),
    ).toBe(true);
  });

  it("drops an edge when neither endpoint is on screen, even zoomed in", () => {
    expect(
      supplementalEdgeVisible(300, 300, 500, 500, padded, true, maxLenSq),
    ).toBe(false);
  });

  it("at the fit-to-graph overview keeps only short edges whose midpoint is in view", () => {
    // Same on-screen-to-far-off-screen edge: dropped in overview mode (midpoint off
    // screen and over the length cap) so the whole-graph view isn't a hairball.
    expect(
      supplementalEdgeVisible(0, 0, 500, 500, padded, false, maxLenSq),
    ).toBe(false);
    // A short edge fully in view still draws in overview mode.
    expect(
      supplementalEdgeVisible(-10, -10, 10, 10, padded, false, maxLenSq),
    ).toBe(true);
  });
});
