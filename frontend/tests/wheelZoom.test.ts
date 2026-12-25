import { describe, expect, it } from "vitest";

import {
  wheelDeltaPixels,
  wheelZoomScale,
  zoomOrthographicViewAtScreenPoint,
} from "../src/lib/wheelZoom";

describe("wheel zoom helpers", () => {
  it("normalizes wheel delta modes into pixels", () => {
    expect(wheelDeltaPixels({ deltaY: 10, deltaMode: 0 })).toBe(10);
    expect(wheelDeltaPixels({ deltaY: 10, deltaMode: 1 })).toBe(160);
    expect(wheelDeltaPixels({ deltaY: 10, deltaMode: 2 })).toBe(1000);
  });

  it("uses exponential zoom scale by scroll distance", () => {
    expect(wheelZoomScale({ deltaY: -80, deltaMode: 0 })).toBeCloseTo(0.5);
    expect(wheelZoomScale({ deltaY: 80, deltaMode: 0 })).toBeCloseTo(2);
  });

  it("keeps the world point under the cursor fixed for orthographic zoom", () => {
    const before = { target: [10, 20, 0] as [number, number, number], zoom: 1 };
    const viewport = { width: 400, height: 300 };
    const screenPoint = { x: 300, y: 125 };
    const worldBefore = screenToWorld(before, screenPoint, viewport);

    const after = zoomOrthographicViewAtScreenPoint({
      viewState: before,
      screenPoint,
      viewport,
      scale: 0.5,
    });
    const worldAfter = screenToWorld(after, screenPoint, viewport);

    expect(after.zoom).toBeCloseTo(2);
    expect(worldAfter.x).toBeCloseTo(worldBefore.x);
    expect(worldAfter.y).toBeCloseTo(worldBefore.y);
  });

  it("honors zoom limits", () => {
    const viewState = { target: [0, 0, 0] as [number, number, number], zoom: 1 };
    const after = zoomOrthographicViewAtScreenPoint({
      viewState,
      screenPoint: { x: 50, y: 50 },
      viewport: { width: 100, height: 100 },
      scale: 0.01,
      maxZoom: 2,
    });

    expect(after.zoom).toBe(2);
  });
});

function screenToWorld(
  viewState: { target: [number, number, number]; zoom: number },
  screenPoint: { x: number; y: number },
  viewport: { width: number; height: number },
) {
  const scale = Math.pow(2, viewState.zoom);
  return {
    x: viewState.target[0] + (screenPoint.x - viewport.width / 2) / scale,
    y: viewState.target[1] + (screenPoint.y - viewport.height / 2) / scale,
  };
}
