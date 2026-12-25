import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import type { I18nContextValue } from "@/lib/i18n";
import type { OperationRunSummary } from "@/modules/approvals/api";
import type { GeoTemporalControllerState } from "../geo/useGeoTemporalController";
import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import {
  spatialOutcomeReplay,
  type SpatialOutcomeReplay,
} from "./spatialOutcome";
import {
  fetchSpatialOperationComparison,
  operationAlternativeLabel,
  type SpatialOperationComparison,
} from "./spatialOperationComparison";
import type { SpatialComparisonBaseline } from "./useSpatialComparisonBaseline";

export function useSpatialOperationReplay({
  temporal,
  models,
  selectedModelId,
  pinSnapshot,
  selectModel,
  showOverlay,
  translate,
}: {
  temporal: GeoTemporalControllerState;
  models: readonly Pick<GeoSiteModel, "id">[];
  selectedModelId: string | null;
  pinSnapshot: (snapshotId: string) => Promise<SpatialComparisonBaseline>;
  selectModel: (modelId: string) => void;
  showOverlay: () => void;
  translate: I18nContextValue["t"];
}) {
  const [replay, setReplay] = useState<SpatialOutcomeReplay | null>(null);
  const [comparison, setComparison] =
    useState<SpatialOperationComparison | null>(null);
  const [activeComparisonRunId, setActiveComparisonRunId] = useState<
    string | null
  >(null);

  useEffect(() => {
    if ((replay || comparison) && !temporal.simulation) {
      setReplay(null);
      setComparison(null);
      setActiveComparisonRunId(null);
    }
  }, [comparison, replay, temporal.simulation]);

  const alignModel = useCallback(
    (baseline: SpatialComparisonBaseline) => {
      const sourceModel = models.find(
        (model) => model.id === baseline.siteModelId,
      );
      if (!sourceModel) {
        throw new Error(
          translate("The operation's exact site model is unavailable"),
        );
      }
      if (sourceModel && selectedModelId !== sourceModel.id) {
        selectModel(sourceModel.id);
      }
      showOverlay();
    },
    [models, selectModel, selectedModelId, showOverlay, translate],
  );

  const compareSnapshot = useCallback(
    (snapshotId: string) => {
      void pinSnapshot(snapshotId)
        .then((baseline) => {
          if (temporal.simulation) temporal.exitSimulation();
          setReplay(null);
          setComparison(null);
          setActiveComparisonRunId(null);
          alignModel(baseline);
          toast.success(
            translate("Verified operation input pinned for comparison"),
          );
        })
        .catch((cause) => showFailure(cause, translate));
    },
    [alignModel, pinSnapshot, temporal, translate],
  );

  const replayRun = useCallback(
    (run: OperationRunSummary) => {
      const next = spatialOutcomeReplay(run);
      if (!next) {
        toast.error(
          translate("This operation has no replayable spatial outcome"),
        );
        return;
      }
      void pinSnapshot(next.snapshotId)
        .then((baseline) => {
          alignModel(baseline);
          setComparison(null);
          setActiveComparisonRunId(null);
          setReplay(next);
          temporal.enterSimulation({
            actionEntityId: next.outcome.trajectories[0]!.entity_id,
            label: next.label,
            startEpochSeconds: baseline.epochSeconds,
            endEpochSeconds:
              baseline.epochSeconds + next.outcome.duration_seconds,
            courses: [],
          });
          toast.success(translate("Simulated outcome ready to replay"));
        })
        .catch((cause) => showFailure(cause, translate));
    },
    [alignModel, pinSnapshot, temporal, translate],
  );

  const compareRuns = useCallback(
    (runs: readonly OperationRunSummary[]) => {
      void fetchSpatialOperationComparison(runs.map((run) => run.id))
        .then(async (next) => {
          const baseline = await pinSnapshot(next.world_snapshot.id);
          if (baseline.siteModelId !== next.site_model_id) {
            throw new Error(
              translate(
                "The operation result does not match its verified world",
              ),
            );
          }
          alignModel(baseline);
          setComparison(next);
          const first = next.alternatives[0]!;
          setActiveComparisonRunId(first.operation_run_id);
          setReplay({
            snapshotId: next.world_snapshot.id,
            label: operationAlternativeLabel(first),
            outcome: first.spatial_outcome,
          });
          temporal.enterSimulation({
            actionEntityId: first.spatial_outcome.trajectories[0]!.entity_id,
            label: translate("Alternate futures"),
            startEpochSeconds: baseline.epochSeconds,
            endEpochSeconds:
              baseline.epochSeconds +
              Math.max(
                ...next.alternatives.map(
                  (alternative) => alternative.spatial_outcome.duration_seconds,
                ),
              ),
            courses: [],
          });
          toast.success(translate("Alternate futures ready to compare"));
        })
        .catch((cause) => showFailure(cause, translate));
    },
    [alignModel, pinSnapshot, temporal, translate],
  );

  const selectComparisonAlternative = useCallback(
    (runId: string) => {
      const alternative = comparison?.alternatives.find(
        (row) => row.operation_run_id === runId,
      );
      if (!alternative || !comparison) return;
      setActiveComparisonRunId(alternative.operation_run_id);
      setReplay({
        snapshotId: comparison.world_snapshot.id,
        label: operationAlternativeLabel(alternative),
        outcome: alternative.spatial_outcome,
      });
    },
    [comparison],
  );

  const exit = useCallback(() => {
    setReplay(null);
    setComparison(null);
    setActiveComparisonRunId(null);
    if (temporal.simulation) temporal.exitSimulation();
  }, [temporal]);

  return {
    activeComparisonRunId,
    compareRuns,
    compareSnapshot,
    comparison,
    exit,
    replay,
    replayRun,
    selectComparisonAlternative,
  };
}

function showFailure(cause: unknown, translate: I18nContextValue["t"]) {
  if (cause instanceof DOMException && cause.name === "AbortError") return;
  toast.error(
    cause instanceof Error
      ? cause.message
      : translate("Could not load the operation input world"),
  );
}
