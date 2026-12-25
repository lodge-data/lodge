import type { SpatialEntityPlacement } from "./spatialPlacements";

export interface SpatialMovement {
  entityId: string;
  name: string;
  from: [number, number, number];
  to: [number, number, number];
  distanceM: number;
}

export interface SpatialComparison {
  baseline: SpatialEntityPlacement[];
  movements: SpatialMovement[];
  appeared: SpatialEntityPlacement[];
  disappeared: SpatialEntityPlacement[];
  maximumDistanceM: number;
}

const MOVEMENT_EPSILON_M = 0.001;

export function compareSpatialPlacements(
  baseline: readonly SpatialEntityPlacement[],
  candidate: readonly SpatialEntityPlacement[],
): SpatialComparison {
  const before = new Map(
    baseline.map((placement) => [placement.entity_id, placement]),
  );
  const after = new Map(
    candidate.map((placement) => [placement.entity_id, placement]),
  );
  const movements: SpatialMovement[] = [];

  for (const placement of candidate) {
    const previous = before.get(placement.entity_id);
    if (!previous) continue;
    const distanceM = Math.hypot(
      placement.position[0] - previous.position[0],
      placement.position[1] - previous.position[1],
      placement.position[2] - previous.position[2],
    );
    if (distanceM >= MOVEMENT_EPSILON_M) {
      movements.push({
        entityId: placement.entity_id,
        name: placement.canonical_name,
        from: previous.position,
        to: placement.position,
        distanceM,
      });
    }
  }

  movements.sort((left, right) => right.distanceM - left.distanceM);
  return {
    baseline: [...baseline],
    movements,
    appeared: candidate.filter((placement) => !before.has(placement.entity_id)),
    disappeared: baseline.filter(
      (placement) => !after.has(placement.entity_id),
    ),
    maximumDistanceM: movements[0]?.distanceM ?? 0,
  };
}
