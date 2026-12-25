import type { GeoTrackScene } from "./geoTracks";

export function mergeProjectedScene(
  baseline: GeoTrackScene | null,
  projection: GeoTrackScene | null,
): GeoTrackScene | null {
  if (!projection) return baseline;
  if (!baseline) return projection;
  const projectedEntityIds = new Set(
    projection.trails.map((trail) => trail.entityId),
  );
  return {
    windowStartEpochSeconds: projection.windowStartEpochSeconds,
    windowEndEpochSeconds: projection.windowEndEpochSeconds,
    trails: [
      ...baseline.trails.filter(
        (trail) => !projectedEntityIds.has(trail.entityId),
      ),
      ...projection.trails,
    ],
    suppliedPaths: baseline.suppliedPaths.filter(
      (path) => !projectedEntityIds.has(path.entityId),
    ),
    fixes: baseline.fixes.filter(
      (fix) => !projectedEntityIds.has(fix.entityId),
    ),
    states: (baseline.states ?? []).filter(
      (state) => !projectedEntityIds.has(state.entityId),
    ),
    incomplete: baseline.incomplete.filter(
      (row) => !projectedEntityIds.has(row.entityId),
    ),
    outOfRangePoints: baseline.outOfRangePoints,
    unpairedPoints: baseline.unpairedPoints ?? 0,
  };
}
