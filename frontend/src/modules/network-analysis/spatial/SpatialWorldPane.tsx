import { useCallback, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";

import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { useTheme } from "@/providers/ThemeProvider";
import { useGraphUndoShortcuts } from "../networkGraphShortcuts";
import {
  DEFAULT_NETWORK_PANE_VISIBILITY,
  type NetworkPaneVisibility,
} from "../networkPaneVisibility";
import type { NetworkPaneHandleRef } from "../paneHandle";
import type { GeoTemporalControllerState } from "../geo/useGeoTemporalController";
import { WorldTimeController } from "../geo/GeoTemporalController";
import { useGeoSiteModels } from "../geo/useGeoSiteModels";
import { SiteModelCanvas } from "./SiteModelCanvas";
import {
  chooseDefaultSpatialModel,
  chooseObservedSpatialModel,
} from "./spatialModelSelection";
import { SpatialComparisonBanner } from "./SpatialComparisonBanner";
import { SpatialContextStatus } from "./SpatialContextStatus.tsx";
import { SpatialDraftInspector } from "./SpatialDraftInspector";
import { SpatialEntityInspector } from "./SpatialEntityInspector";
import { SpatialEmptyWorldStatus } from "./SpatialEmptyWorldStatus";
import { SpatialOperationComparisonPanel } from "./SpatialOperationComparisonPanel";
import { SpatialSplitView } from "./SpatialSplitView";
import { SpatialPaneHeaderControls } from "./SpatialPaneHeaderControls";
import { useSpatialEntitySelection } from "./useSpatialEntitySelection";
import { useSpatialComparisonBaseline } from "./useSpatialComparisonBaseline";
import { compareSpatialPlacements } from "./spatialComparison";
import {
  spatialOutcomePlacements,
  spatialOutcomeVisualState,
} from "./spatialOutcome";
import { useSpatialPlacements } from "./useSpatialPlacements";
import {
  SpatialPlacementSummary,
  type SpatialSummaryAnchor,
} from "./SpatialPlacementSummary";
import { useSpatialCoverageProjection } from "./useSpatialCoverageProjection";
import { spatialCoverageCounts } from "./spatialCoverage";
import { useSpatialOperationReplay } from "./useSpatialOperationReplay";
import { useSpatialOperationalMapLive } from "./useSpatialOperationalMapLive";
import { SPATIAL_ALTERNATIVE_COLORS } from "./spatialOperationComparison";
import { useSaveSpatialDraftRevision } from "./useSaveSpatialDraftRevision";
import { useSpatialDraftHistory } from "./useSpatialDraftHistory";
import { useSpatialPaneState } from "./useSpatialPaneState";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { NodeSummaryCardOptions } from "../nodeSummaryCard";

export function SpatialWorldPane({
  temporal,
  visibility = DEFAULT_NETWORK_PANE_VISIBILITY,
  headerToolsSlot = null,
  headerSearchSlot = null,
  detailSlot,
  isActive = false,
  initialState,
  handleRef,
  summaryCard = null,
  onCardLink,
  onOpenEntityPage,
}: {
  temporal: GeoTemporalControllerState;
  visibility?: NetworkPaneVisibility;
  headerToolsSlot?: HTMLElement | null;
  headerSearchSlot?: HTMLElement | null;
  detailSlot?: HTMLElement | null;
  isActive?: boolean;
  initialState?: Record<string, unknown> | null;
  handleRef?: NetworkPaneHandleRef;
  summaryCard?: NodeSummaryCardOptions | null;
  onCardLink?: (action: string, entityId: string) => void;
  onOpenEntityPage?: (entityId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const popoverBoundaryRef = useRef<HTMLDivElement>(null);
  const { projectId: routeProjectId } = useParams<{ projectId?: string }>();
  const { activeProjectId } = useActiveProject();
  const projectId = routeProjectId ?? activeProjectId ?? "";
  const { resolved: theme } = useTheme();
  const { activeEnvironment } = useProjectBranch();
  const selection = useSpatialEntitySelection(projectId);
  const selectionHandle = useMemo(
    () => ({ entityId: selection.selectedEntityId, select: selection.select }),
    [selection.select, selection.selectedEntityId],
  );
  const { models, loading, error, refresh } = useGeoSiteModels(
    projectId,
    theme,
  );
  const readyModels = useMemo(
    () =>
      models
        .filter(
          (model) =>
            model.source_format === "glb" &&
            model.status === "ready" &&
            model.root_url,
        )
        .sort((left, right) => right.version - left.version),
    [models],
  );
  const {
    selectedModelId,
    setSelectedModelId,
    observedModelId,
    setObservedModelId,
    displayMode,
    setDisplayMode,
    editTool,
    setEditTool,
    cameraState,
    setCameraState,
    observedCameraState,
    setObservedCameraState,
  } = useSpatialPaneState(initialState, handleRef, selectionHandle);
  const [editing, setEditing] = useState(false);
  const [fitViewRequest, setFitViewRequest] = useState(0);
  const selectedModel =
    readyModels.find((model) => model.id === selectedModelId) ??
    chooseDefaultSpatialModel(readyModels);
  const observedModel =
    readyModels.find((model) => model.id === observedModelId) ??
    chooseObservedSpatialModel(readyModels, selectedModel);
  const [timelineCollapsed, setTimelineCollapsed] = useState(false);
  const selectEntity = selection.select;
  const [summary, setSummary] = useState<SpatialSummaryAnchor | null>(null);
  const selectSpatialEntity = useCallback(
    (entityId: string | null, anchor?: { x: number; y: number }) => {
      selectEntity(entityId);
      setSummary(
        entityId && anchor ? { entityId, x: anchor.x, y: anchor.y } : null,
      );
    },
    [selectEntity],
  );
  const pendingModel = models.find(
    (model) =>
      model.source_format === "glb" &&
      (model.status === "queued" || model.status === "validating"),
  );
  const failedModel = models.find(
    (model) => model.source_format === "glb" && model.status === "failed",
  );
  const spatialComparison = useSpatialComparisonBaseline();
  const operationReplay = useSpatialOperationReplay({
    temporal,
    translate: i18nT,
    models: readyModels,
    selectedModelId: selectedModel?.id ?? null,
    pinSnapshot: spatialComparison.pinSnapshot,
    selectModel: (modelId) => {
      setSelectedModelId(modelId);
      setCameraState(null);
    },
    showOverlay: () => setDisplayMode("overlay"),
  });
  const spatial = useSpatialPlacements(
    selectedModel?.id ?? null,
    operationReplay.replay && spatialComparison.baseline
      ? spatialComparison.baseline.epochSeconds
      : temporal.selection.playheadEpochSeconds,
    temporal.liveRevision,
  );
  const coverage = useSpatialCoverageProjection(
    selectedModel?.id ?? null,
    selectedModel?.facility_entity_id ?? null,
    temporal.selection.playheadEpochSeconds,
    temporal.liveRevision,
  );
  const liveStatus = useSpatialOperationalMapLive({
    projectId,
    enabled: Boolean(projectId && selectedModel),
    temporal,
  });
  const coverageCounts = coverage.projection
    ? spatialCoverageCounts(coverage.projection)
    : null;
  const currentDraftScope = `${activeEnvironment?.id ?? "main"}:${selectedModel?.id ?? "none"}`;
  const draftHistory = useSpatialDraftHistory(currentDraftScope);
  const scopedDrafts = draftHistory.drafts;
  const replayOffsetSeconds = spatialComparison.baseline
    ? temporal.selection.playheadEpochSeconds -
      spatialComparison.baseline.epochSeconds
    : 0;
  const replayPlacements = useMemo(
    () =>
      operationReplay.replay && spatialComparison.baseline
        ? spatialOutcomePlacements(
            spatialComparison.baseline.placements,
            operationReplay.replay.outcome,
            replayOffsetSeconds,
          )
        : spatial.placements,
    [
      operationReplay.replay,
      spatial.placements,
      spatialComparison.baseline,
      replayOffsetSeconds,
    ],
  );
  const replayVisualState = useMemo(
    () =>
      operationReplay.replay
        ? spatialOutcomeVisualState(
            operationReplay.replay.outcome,
            replayOffsetSeconds,
          )
        : null,
    [operationReplay.replay, replayOffsetSeconds],
  );
  const editingCurrent = editing && !operationReplay.replay;
  const displayedPlacements = useMemo(
    () =>
      replayPlacements.map(
        (placement) => scopedDrafts.get(placement.entity_id) ?? placement,
      ),
    [replayPlacements, scopedDrafts],
  );
  const comparisonTrajectoryGroups = useMemo(
    () =>
      operationReplay.comparison?.alternatives.map((alternative, index) => ({
        id: alternative.operation_run_id,
        color: SPATIAL_ALTERNATIVE_COLORS[index]!,
        trajectories: alternative.spatial_outcome.trajectories,
      })) ?? [],
    [operationReplay.comparison],
  );
  const comparison = useMemo(
    () =>
      spatialComparison.baseline && (!spatial.loading || operationReplay.replay)
        ? compareSpatialPlacements(
            spatialComparison.baseline.placements,
            displayedPlacements,
          )
        : null,
    [
      displayedPlacements,
      operationReplay.replay,
      spatial.loading,
      spatialComparison.baseline,
    ],
  );
  const selectedDraft = displayedPlacements.find(
    (placement) => placement.entity_id === selection.selectedEntityId,
  );
  const draftRevision = useSaveSpatialDraftRevision({
    model: selectedModel,
    hasBranch: Boolean(activeEnvironment),
    changedCount: scopedDrafts.size,
    placements: displayedPlacements,
    refresh,
    onSaved: (modelId) => {
      setSelectedModelId(modelId);
      draftHistory.discard();
      setEditing(false);
    },
  });

  function updateDraftPlacement(
    entityId: string,
    update: {
      position: [number, number, number];
      orientation_degrees: [number, number, number];
      dimensions_m?: [number, number, number];
    },
  ) {
    const source = displayedPlacements.find(
      (placement) => placement.entity_id === entityId,
    );
    if (!source || source.geometry.kind !== "box") return;
    const sourceDimensions = source.geometry.dimensions_m;
    draftHistory.update(entityId, {
      ...source,
      position: update.position,
      orientation_degrees: update.orientation_degrees,
      geometry: {
        kind: "box",
        dimensions_m: update.dimensions_m ?? sourceDimensions,
      },
    });
  }

  useGraphUndoShortcuts({
    active: isActive && editingCurrent,
    canUndo: draftHistory.canUndo,
    canRedo: draftHistory.canRedo,
    onUndo: draftHistory.undo,
    onRedo: draftHistory.redo,
  });
  return (
    <div className="relative h-full min-h-0 overflow-hidden bg-[#090c12]">
      <div
        ref={popoverBoundaryRef}
        className="pointer-events-none absolute inset-y-0 left-0"
        style={{ right: "var(--network-inspector-width, 0px)" }}
        aria-hidden="true"
      />
      {selectedModel && observedModel && displayMode === "split" ? (
        <SpatialSplitView
          showControls={visibility.canvasTools}
          observedModel={observedModel}
          reconstructionModel={selectedModel}
          models={readyModels}
          onObservedModelChange={(modelId) => {
            setObservedModelId(modelId);
            setObservedCameraState(null);
          }}
          onReconstructionModelChange={(modelId) => {
            setSelectedModelId(modelId);
            spatialComparison.clear();
            operationReplay.exit();
            setCameraState(null);
          }}
          placements={displayedPlacements}
          coverage={coverage.projection}
          trajectories={operationReplay.replay?.outcome.trajectories}
          visualState={replayVisualState}
          selectedEntityId={selection.selectedEntityId}
          selectedRelationships={selection.entity?.relationships ?? []}
          onSelectEntity={selectSpatialEntity}
          editing={editingCurrent}
          editTool={editTool}
          onEditPlacement={updateDraftPlacement}
          onEditStart={draftHistory.begin}
          onEditCommit={draftHistory.commit}
          observedCamera={observedCameraState}
          onObservedCameraChange={setObservedCameraState}
          reconstructionCamera={cameraState}
          onReconstructionCameraChange={setCameraState}
        />
      ) : selectedModel ? (
        <SiteModelCanvas
          model={selectedModel}
          placements={displayedPlacements}
          comparison={comparison}
          coverage={coverage.projection}
          trajectories={
            operationReplay.comparison
              ? undefined
              : operationReplay.replay?.outcome.trajectories
          }
          trajectoryGroups={comparisonTrajectoryGroups}
          visualState={replayVisualState}
          selectedEntityId={selection.selectedEntityId}
          selectedRelationships={selection.entity?.relationships ?? []}
          onSelectEntity={selectSpatialEntity}
          displayMode={displayMode === "split" ? "overlay" : displayMode}
          editable={editingCurrent}
          editTool={editTool}
          onEditPlacement={updateDraftPlacement}
          onEditStart={draftHistory.begin}
          onEditCommit={draftHistory.commit}
          cameraState={cameraState}
          fitViewRequest={fitViewRequest}
          onCameraChange={setCameraState}
        />
      ) : null}
      {selectedModel ? (
        <SpatialEmptyWorldStatus
          displayMode={displayMode}
          error={spatial.error}
          live={temporal.live}
          loading={spatial.loading}
          placementCount={displayedPlacements.length}
          playheadEpochSeconds={temporal.selection.playheadEpochSeconds}
          replaying={operationReplay.replay !== null}
          onGoLive={temporal.goLive}
        />
      ) : null}
      <SpatialPaneHeaderControls
        visibility={visibility}
        toolsSlot={headerToolsSlot}
        searchSlot={headerSearchSlot}
        models={readyModels}
        selectedModel={selectedModel}
        projectId={projectId}
        refresh={refresh}
        displayMode={displayMode}
        hasBranch={Boolean(activeEnvironment)}
        editing={editingCurrent}
        editTool={editTool}
        canUndo={draftHistory.canUndo}
        canRedo={draftHistory.canRedo}
        dirty={draftHistory.dirty}
        locked={operationReplay.replay !== null}
        comparisonActive={spatialComparison.baseline !== null}
        comparisonDisabled={
          !selectedModel ||
          (spatialComparison.baseline === null && spatial.loading)
        }
        onModelChange={(modelId) => {
          setSelectedModelId(modelId);
          spatialComparison.clear();
          operationReplay.exit();
          setCameraState(null);
        }}
        onToggleEditing={() => setEditing((value) => !value)}
        onUndo={draftHistory.undo}
        onRedo={draftHistory.redo}
        onDiscard={draftHistory.discard}
        onEditToolChange={setEditTool}
        onDisplayModeChange={setDisplayMode}
        onFitView={() => setFitViewRequest((request) => request + 1)}
        onToggleComparison={() => {
          if (spatialComparison.baseline) {
            spatialComparison.clear();
            operationReplay.exit();
          } else {
            operationReplay.exit();
            spatialComparison.pinTimeline(
              temporal.selection.playheadEpochSeconds,
              spatial.placements,
            );
          }
        }}
      />

      {operationReplay.comparison ? (
        <SpatialOperationComparisonPanel
          comparison={operationReplay.comparison}
          activeRunId={operationReplay.activeComparisonRunId}
          onSelect={operationReplay.selectComparisonAlternative}
          onClose={() => {
            operationReplay.exit();
            spatialComparison.clear();
          }}
        />
      ) : spatialComparison.baseline ? (
        <SpatialComparisonBanner
          branchName={activeEnvironment?.name ?? "Main"}
          baselineEpochSeconds={spatialComparison.baseline.epochSeconds}
          candidateEpochSeconds={temporal.selection.playheadEpochSeconds}
          baselineLabel={
            spatialComparison.baseline.label
              ? i18nT(spatialComparison.baseline.label)
              : null
          }
          baselineContentHash={spatialComparison.baseline.contentHash}
          loading={spatial.loading && !operationReplay.replay}
          comparison={comparison}
        />
      ) : null}

      {editingCurrent && selectedDraft?.geometry.kind === "box" ? (
        <SpatialDraftInspector
          placement={selectedDraft}
          changedCount={scopedDrafts.size}
          onChange={(update) => {
            draftHistory.begin();
            updateDraftPlacement(selectedDraft.entity_id, update);
            draftHistory.commit();
          }}
          onRevert={draftHistory.discard}
          onSave={() => void draftRevision.save()}
          saving={draftRevision.saving}
        />
      ) : null}

      {!loading && !selectedModel ? (
        <div className="absolute inset-0 grid place-items-center px-6 text-center">
          <div className="max-w-md text-sm text-zinc-300">
            {error ??
              (pendingModel
                ? `Validating ${pendingModel.name}…`
                : failedModel?.error) ??
              i18nT(
                "Search for a room or facility above, then upload a GLB room scan or CAD export.",
              )}
          </div>
        </div>
      ) : null}
      {selectedModel && visibility.canvasTools ? (
        <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/75 to-transparent px-3 pb-2 pt-10 text-caption text-slate-300">
          {i18nT(
            "Local metric space · Drag to orbit · Right-drag to pan · Scroll to zoom",
          )}
        </div>
      ) : null}
      <SpatialContextStatus
        visible={visibility.status !== false}
        placements={displayedPlacements}
        selectedEntityId={selection.selectedEntityId}
        selectedEntity={selection.entity}
        selectionLoading={selection.loading}
        coverage={coverage.projection}
        coverageCounts={coverageCounts}
      />
      {(spatial.error || coverage.error || selection.error) && (
        <div className="absolute bottom-2 left-2 z-20 max-w-80 rounded border border-red-400/25 bg-zinc-950/95 px-2 py-1 text-xs text-red-300">
          {spatial.error ?? coverage.error ?? selection.error}
        </div>
      )}
      {visibility.timeline ? (
        <div
          className="pointer-events-none absolute bottom-3 left-3 z-20 flex justify-center"
          style={{
            right: "calc(0.75rem + var(--network-inspector-width, 0px))",
          }}
        >
          <WorldTimeController
            controller={temporal}
            liveStatus={liveStatus}
            currentStateLabel={defineSourceText("Model geometry fixed")}
            currentStateDescription={defineSourceText(
              "The room mesh is static. Observations, actors, and simulated tasks use the selected world time.",
            )}
            collapsed={timelineCollapsed}
            onCollapsedChange={setTimelineCollapsed}
          />
        </div>
      ) : null}
      {projectId && visibility.inspector ? (
        <SpatialEntityInspector
          modelId={selectedModel?.id ?? null}
          entity={selection.entity}
          loading={selection.loading}
          projectId={projectId}
          detailSlot={detailSlot}
          isActive={isActive}
          playheadEpochSeconds={temporal.selection.playheadEpochSeconds}
          refreshToken={temporal.liveRevision}
          live={temporal.live}
          onClose={selection.clear}
          onNavigate={selection.select}
          onCompareWorldSnapshot={operationReplay.compareSnapshot}
          onReplaySpatialOutcome={operationReplay.replayRun}
          onCompareSpatialOutcomes={operationReplay.compareRuns}
        />
      ) : null}
      <SpatialPlacementSummary
        active={isActive}
        boundaryElement={popoverBoundaryRef.current}
        canOpenDetails={Boolean(detailSlot) && visibility.inspector}
        cardOptions={summaryCard}
        onCardLink={onCardLink}
        onClose={() => setSummary(null)}
        onNavigate={selectSpatialEntity}
        onOpenDetails={selection.select}
        onOpenEntityPage={onOpenEntityPage}
        placements={displayedPlacements}
        projectId={projectId}
        summary={summary}
      />
    </div>
  );
}
