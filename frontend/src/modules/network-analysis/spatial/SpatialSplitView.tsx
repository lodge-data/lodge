import { useState } from "react";
import { IconFocus2 } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import { SiteModelCanvas } from "./SiteModelCanvas";
import type { SpatialCameraState, SpatialEditTool } from "./spatialCanvasTypes";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import type { SpatialCoverageProjection } from "./spatialCoverage";
import type { SpatialOutcomeTrajectory } from "./spatialOutcome";
import type { SpatialVisualState } from "./spatialVisualOutcome";
import { SpatialModelSelect } from "./SpatialModelSelect";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { SpatialRelationship } from "./spatialDependencies";

export function SpatialSplitView({
  showControls = true,
  observedModel,
  reconstructionModel,
  models,
  onObservedModelChange,
  onReconstructionModelChange,
  placements,
  coverage,
  trajectories,
  visualState,
  selectedEntityId,
  selectedRelationships,
  onSelectEntity,
  editing,
  editTool,
  onEditPlacement,
  onEditStart,
  onEditCommit,
  observedCamera,
  onObservedCameraChange,
  reconstructionCamera,
  onReconstructionCameraChange,
}: {
  showControls?: boolean;
  observedModel: GeoSiteModel;
  reconstructionModel: GeoSiteModel;
  models: readonly GeoSiteModel[];
  onObservedModelChange: (modelId: string) => void;
  onReconstructionModelChange: (modelId: string) => void;
  placements: readonly SpatialEntityPlacement[];
  coverage: SpatialCoverageProjection | null;
  trajectories: readonly SpatialOutcomeTrajectory[] | undefined;
  visualState: SpatialVisualState | null;
  selectedEntityId: string | null;
  selectedRelationships: readonly SpatialRelationship[];
  onSelectEntity: (
    entityId: string | null,
    anchor?: { x: number; y: number },
  ) => void;
  editing: boolean;
  editTool: SpatialEditTool;
  onEditPlacement: (
    entityId: string,
    update: {
      position: [number, number, number];
      orientation_degrees: [number, number, number];
      dimensions_m?: [number, number, number];
    },
  ) => void;
  onEditStart: () => void;
  onEditCommit: () => void;
  observedCamera: SpatialCameraState | null;
  onObservedCameraChange: (camera: SpatialCameraState) => void;
  reconstructionCamera: SpatialCameraState | null;
  onReconstructionCameraChange: (camera: SpatialCameraState) => void;
}) {
  const { t: i18nT } = useI18n();
  const [observedFitRequest, setObservedFitRequest] = useState(0);
  const [reconstructionFitRequest, setReconstructionFitRequest] = useState(0);
  return (
    <div className="absolute inset-0 grid grid-cols-2 gap-px bg-white/15">
      <div className="relative min-w-0 overflow-hidden">
        <SiteModelCanvas
          model={observedModel}
          displayMode="scan"
          selectedEntityId={selectedEntityId}
          onSelectEntity={onSelectEntity}
          cameraState={observedCamera}
          fitViewRequest={observedFitRequest}
          onCameraChange={onObservedCameraChange}
        />
        {showControls ? (
          <>
            <div className="absolute left-2 top-2 z-10 max-w-[calc(100%-3.5rem)]">
              <SpatialModelSelect
                ariaLabel={defineSourceText("Observed spatial model")}
                models={models}
                selected={observedModel}
                onChange={onObservedModelChange}
                compact
              />
            </div>
            <FitViewButton
              label={defineSourceText("Fit observed scan")}
              onClick={() => setObservedFitRequest((request) => request + 1)}
            />
          </>
        ) : null}
        <div className="pointer-events-none absolute bottom-8 left-2 text-caption text-white/80">
          {i18nT("Observed scan")}
        </div>
      </div>
      <div className="relative min-w-0 overflow-hidden">
        <SiteModelCanvas
          model={reconstructionModel}
          placements={placements}
          coverage={coverage}
          trajectories={trajectories}
          visualState={visualState}
          displayMode="reconstruction"
          selectedEntityId={selectedEntityId}
          selectedRelationships={selectedRelationships}
          onSelectEntity={onSelectEntity}
          editable={editing}
          editTool={editTool}
          onEditPlacement={onEditPlacement}
          onEditStart={onEditStart}
          onEditCommit={onEditCommit}
          cameraState={reconstructionCamera}
          fitViewRequest={reconstructionFitRequest}
          onCameraChange={onReconstructionCameraChange}
        />
        {showControls ? (
          <>
            <div className="absolute left-2 top-2 z-10 max-w-[calc(100%-3.5rem)]">
              <SpatialModelSelect
                ariaLabel={defineSourceText("Reconstruction spatial model")}
                models={models}
                selected={reconstructionModel}
                onChange={onReconstructionModelChange}
                compact
              />
            </div>
            <FitViewButton
              label={defineSourceText("Fit reconstruction")}
              onClick={() =>
                setReconstructionFitRequest((request) => request + 1)
              }
            />
          </>
        ) : null}
        <div className="pointer-events-none absolute bottom-8 left-2 text-caption text-white/80">
          {i18nT("Reconstructed entities")}
        </div>
      </div>
    </div>
  );
}

export function FitViewButton({
  label,
  onClick,
  floating = true,
}: {
  label: string;
  onClick: () => void;
  floating?: boolean;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          size="icon"
          variant="secondary"
          className={
            floating
              ? "absolute right-2 top-2 z-10 size-[30px]"
              : "size-[30px] shrink-0"
          }
          aria-label={label}
          onClick={onClick}
        >
          <IconFocus2 className="size-4" />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom">{label}</TooltipContent>
    </Tooltip>
  );
}
