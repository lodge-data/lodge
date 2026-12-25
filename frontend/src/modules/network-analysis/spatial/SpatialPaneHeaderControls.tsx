import { createPortal } from "react-dom";

import type { NetworkPaneVisibility } from "../networkPaneVisibility";
import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import { FitViewButton } from "./SpatialSplitView";
import { SpatialComparisonControl } from "./SpatialComparisonControl";
import { SpatialEditControls } from "./SpatialEditControls";
import { SpatialModelSelect } from "./SpatialModelSelect";
import { SpatialUploadControls } from "./SpatialUploadControls";
import type { SpatialDisplayMode, SpatialEditTool } from "./spatialCanvasTypes";
import { defineSourceText } from "@/lib/i18n";

interface SpatialPaneHeaderControlsProps {
  visibility: NetworkPaneVisibility;
  toolsSlot: HTMLElement | null;
  searchSlot: HTMLElement | null;
  models: readonly GeoSiteModel[];
  selectedModel: GeoSiteModel | null;
  projectId: string;
  refresh: () => Promise<unknown>;
  displayMode: SpatialDisplayMode | "split";
  hasBranch: boolean;
  editing: boolean;
  editTool: SpatialEditTool;
  canUndo: boolean;
  canRedo: boolean;
  dirty: boolean;
  locked: boolean;
  comparisonActive: boolean;
  comparisonDisabled: boolean;
  onModelChange: (modelId: string) => void;
  onToggleEditing: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onDiscard: () => void;
  onEditToolChange: (tool: SpatialEditTool) => void;
  onDisplayModeChange: (mode: SpatialDisplayMode | "split") => void;
  onFitView: () => void;
  onToggleComparison: () => void;
}

/**
 * Spatial authoring chrome lives in the pane header, never over the model.
 * The header owns horizontal overflow, so narrow app panes retain one stable
 * row instead of wrapping controls across the scene.
 */
export function SpatialPaneHeaderControls({
  visibility,
  toolsSlot,
  searchSlot,
  models,
  selectedModel,
  projectId,
  refresh,
  displayMode,
  hasBranch,
  editing,
  editTool,
  canUndo,
  canRedo,
  dirty,
  locked,
  comparisonActive,
  comparisonDisabled,
  onModelChange,
  onToggleEditing,
  onUndo,
  onRedo,
  onDiscard,
  onEditToolChange,
  onDisplayModeChange,
  onFitView,
  onToggleComparison,
}: SpatialPaneHeaderControlsProps) {
  return (
    <>
      {visibility.search && searchSlot
        ? createPortal(
            <SpatialUploadControls
              compact
              projectId={projectId}
              refresh={refresh}
            />,
            searchSlot,
          )
        : null}
      {visibility.canvasTools && toolsSlot
        ? createPortal(
            <div
              className="flex min-w-max flex-nowrap items-center gap-1"
              data-testid="spatial-header-tools"
            >
              {displayMode !== "split" ? (
                <SpatialModelSelect
                  compact
                  models={models}
                  selected={selectedModel}
                  onChange={onModelChange}
                />
              ) : null}
              <SpatialEditControls
                hasBranch={hasBranch}
                hasModel={Boolean(selectedModel)}
                displayMode={displayMode}
                editing={editing}
                editTool={editTool}
                canUndo={canUndo}
                canRedo={canRedo}
                dirty={dirty}
                locked={locked}
                onToggleEditing={onToggleEditing}
                onUndo={onUndo}
                onRedo={onRedo}
                onDiscard={onDiscard}
                onEditToolChange={onEditToolChange}
                onDisplayModeChange={onDisplayModeChange}
              />
              <FitViewButton
                floating={false}
                label={defineSourceText("Fit spatial scene")}
                onClick={onFitView}
              />
              <SpatialComparisonControl
                active={comparisonActive}
                disabled={comparisonDisabled}
                onToggle={onToggleComparison}
              />
            </div>,
            toolsSlot,
          )
        : null}
    </>
  );
}
