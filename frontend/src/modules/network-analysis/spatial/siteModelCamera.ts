import type { SiteModelEdge } from "../geo/siteModelEdges";

export interface SiteModelCameraFit {
  target: [number, number, number];
  zoom: number;
}

/** Fit arbitrary CAD/scan units into an OrbitView without assuming a building size. */
export function fitSiteModelCamera(
  edges: readonly SiteModelEdge[],
  viewportWidth: number,
  viewportHeight: number,
): SiteModelCameraFit {
  if (edges.length === 0) return { target: [0, 0, 0], zoom: 0 };
  const minimum = [Infinity, Infinity, Infinity];
  const maximum = [-Infinity, -Infinity, -Infinity];
  for (const edge of edges) {
    for (const point of [edge.sourcePosition, edge.targetPosition]) {
      for (let axis = 0; axis < 3; axis += 1) {
        minimum[axis] = Math.min(minimum[axis], point[axis]);
        maximum[axis] = Math.max(maximum[axis], point[axis]);
      }
    }
  }
  const spans = maximum.map((value, axis) => value - minimum[axis]);
  const extent = Math.max(...spans, Number.EPSILON);
  const availablePixels = Math.max(
    1,
    Math.min(viewportWidth, viewportHeight) * 0.72,
  );
  return {
    target: [
      (minimum[0] + maximum[0]) / 2,
      (minimum[1] + maximum[1]) / 2,
      (minimum[2] + maximum[2]) / 2,
    ],
    zoom: Math.max(-10, Math.min(20, Math.log2(availablePixels / extent))),
  };
}
