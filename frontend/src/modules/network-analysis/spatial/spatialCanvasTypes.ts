import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import type { SpatialComparison } from "./spatialComparison";
import type { SpatialCoverageProjection } from "./spatialCoverage";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import type { SpatialOutcomeTrajectory } from "./spatialOutcome";
import type { SpatialVisualState } from "./spatialVisualOutcome";
import type { SpatialRelationship } from "./spatialDependencies";

export type SpatialDisplayMode = "scan" | "overlay" | "reconstruction";
export type SpatialEditTool = "translate" | "rotate" | "scale";

export interface SpatialCameraState {
  position: [number, number, number];
  target: [number, number, number];
}

export interface SpatialPlacementUpdate {
  position: [number, number, number];
  orientation_degrees: [number, number, number];
  dimensions_m?: [number, number, number];
}

export interface SpatialTrajectoryGroup {
  id: string;
  color: string;
  trajectories: readonly SpatialOutcomeTrajectory[];
}

export interface SiteModelCanvasProps {
  model: GeoSiteModel | null;
  placements?: readonly SpatialEntityPlacement[];
  comparison?: SpatialComparison | null;
  coverage?: SpatialCoverageProjection | null;
  trajectories?: readonly SpatialOutcomeTrajectory[];
  trajectoryGroups?: readonly SpatialTrajectoryGroup[];
  visualState?: SpatialVisualState | null;
  selectedEntityId?: string | null;
  selectedRelationships?: readonly SpatialRelationship[];
  onSelectEntity?: (
    entityId: string | null,
    anchor?: { x: number; y: number },
  ) => void;
  displayMode?: SpatialDisplayMode;
  editable?: boolean;
  editTool?: SpatialEditTool;
  cameraState?: SpatialCameraState | null;
  fitViewRequest?: number;
  onCameraChange?: (camera: SpatialCameraState) => void;
  onEditStart?: () => void;
  onEditPlacement?: (entityId: string, update: SpatialPlacementUpdate) => void;
  onEditCommit?: () => void;
}
