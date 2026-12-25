import { useState } from "react";
import { createPortal } from "react-dom";

import type { OperationRunSummary } from "@/modules/approvals/api";
import { EntityActionOverlay } from "../EntityActionOverlay";
import { EntityDetailPanel } from "../EntityDetailPanel";
import type { EntityDetail } from "../types";
import { SpatialBeliefSection } from "./SpatialBeliefSection";
import { useSpatialBelief } from "./useSpatialBelief";

export function SpatialEntityInspector({
  modelId,
  entity,
  loading,
  projectId,
  detailSlot,
  isActive,
  playheadEpochSeconds,
  refreshToken,
  live,
  onClose,
  onNavigate,
  onCompareWorldSnapshot,
  onReplaySpatialOutcome,
  onCompareSpatialOutcomes,
}: {
  modelId: string | null;
  entity: EntityDetail | null;
  loading: boolean;
  projectId: string;
  detailSlot?: HTMLElement | null;
  isActive: boolean;
  playheadEpochSeconds: number;
  refreshToken: number;
  live: boolean;
  onClose: () => void;
  onNavigate: (entityId: string) => void;
  onCompareWorldSnapshot: (snapshotId: string) => void;
  onReplaySpatialOutcome: (run: OperationRunSummary) => void;
  onCompareSpatialOutcomes: (runs: readonly OperationRunSummary[]) => void;
}) {
  const [actionsOpen, setActionsOpen] = useState(false);
  const [candidateTransformId, setCandidateTransformId] = useState<
    string | null
  >(null);
  const belief = useSpatialBelief(
    modelId,
    entity?.id ?? null,
    playheadEpochSeconds,
    refreshToken,
  );

  const openActions = (candidateId: string | null = null) => {
    setCandidateTransformId(candidateId);
    setActionsOpen(true);
  };

  return (
    <>
      {detailSlot && isActive && (entity || loading)
        ? createPortal(
            <EntityDetailPanel
              entity={entity}
              projectId={projectId}
              loading={loading}
              asOfEpochSeconds={playheadEpochSeconds}
              canUseActions={live}
              onOpenActions={() => openActions()}
              onCompareWorldSnapshot={onCompareWorldSnapshot}
              onReplaySpatialOutcome={onReplaySpatialOutcome}
              onCompareSpatialOutcomes={onCompareSpatialOutcomes}
              onClose={onClose}
              onNavigate={onNavigate}
              overviewAddon={
                <SpatialBeliefSection
                  detail={belief.belief}
                  loading={belief.loading}
                  error={belief.error}
                  canChoose={live}
                  onChoose={(transformId) => openActions(transformId)}
                />
              }
            />,
            detailSlot,
          )
        : null}
      {entity ? (
        <EntityActionOverlay
          key={candidateTransformId ?? "general"}
          entity={entity}
          projectId={projectId}
          open={actionsOpen}
          canUseActions={live}
          onOpenChange={setActionsOpen}
          onCompareWorldSnapshot={onCompareWorldSnapshot}
          onReplaySpatialOutcome={onReplaySpatialOutcome}
          onCompareSpatialOutcomes={onCompareSpatialOutcomes}
          initialOperationDriver={
            candidateTransformId ? "spatial_candidate_selection" : null
          }
          initialParameters={
            candidateTransformId
              ? { candidate_transform_id: candidateTransformId }
              : {}
          }
        />
      ) : null}
    </>
  );
}
