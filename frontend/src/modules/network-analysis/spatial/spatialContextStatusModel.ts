import type { EntityDetail } from "../entity-types";
import type { SpatialCoverageProjection } from "./spatialCoverage";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import { spatialPlacementAssuranceLabel } from "./spatialPlacements";
import { spatialDependencyLinks } from "./spatialDependencies";

export type SpatialContextStatus =
  | {
      kind: "selection";
      name: string;
      placedDependencyCount: number;
      governedRelationshipCount: number;
      loading: boolean;
      assuranceLabel: string;
    }
  | {
      kind: "coverage";
      free: number;
      occupied: number;
      uncertain: number;
      frontierCount: number;
      resolutionCentimetres: number;
    }
  | { kind: "inventory"; governedObjectCount: number };

export function spatialContextStatus({
  placements,
  selectedEntityId,
  selectedEntity,
  selectionLoading,
  coverage,
  coverageCounts,
}: {
  placements: readonly SpatialEntityPlacement[];
  selectedEntityId: string | null;
  selectedEntity: EntityDetail | null;
  selectionLoading: boolean;
  coverage: SpatialCoverageProjection | null;
  coverageCounts: { free: number; occupied: number; uncertain: number } | null;
}): SpatialContextStatus {
  if (selectedEntityId) {
    const placement = placements.find(
      (item) => item.entity_id === selectedEntityId,
    );
    const relationships = selectedEntity?.relationships ?? [];
    return {
      kind: "selection",
      name: selectedEntity?.canonical_name ?? "Selected object",
      placedDependencyCount: spatialDependencyLinks(
        selectedEntityId,
        placements,
        relationships,
      ).length,
      governedRelationshipCount:
        selectedEntity?.relationships_window?.total ?? relationships.length,
      loading: selectionLoading,
      assuranceLabel: placement
        ? spatialPlacementAssuranceLabel(placement)
        : "Placement not shown",
    };
  }
  if (
    coverage &&
    coverageCounts &&
    (coverage.cell_count > 0 ||
      coverage.frontier_count > 0 ||
      coverage.ray_count > 0 ||
      coverage.observer_tracks.length > 0)
  ) {
    return {
      kind: "coverage",
      ...coverageCounts,
      frontierCount: coverage.frontier_count,
      resolutionCentimetres: Math.round(coverage.resolution_m * 100),
    };
  }
  return { kind: "inventory", governedObjectCount: placements.length };
}
