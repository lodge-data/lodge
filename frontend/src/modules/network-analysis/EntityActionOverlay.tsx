import { useEffect, useMemo, useState } from "react";
import { IconAlertTriangle } from "@tabler/icons-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  isAwaitingReview,
  isOpenRun,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import { OperationReviewCard } from "@/modules/approvals/OperationReviewCard";
import {
  getEntityOperationRuns,
  getEntityOperations,
  type EntityOperationType,
} from "@/modules/operations/entityAttentionApi";
import type { EntityDetail } from "./types";
import { ActiveRunRow, OperationProposal } from "./EntityActionControls";
import { courseOfAction } from "./courseOfAction";
import { CourseOfActionComparison } from "./CourseOfActionComparison";
import { EntityActionHistory } from "./EntityActionHistory";
import { operationForDriver } from "./entityOperationSelection";
import {
  actionSimulationForOperation,
  type GeoActionSimulation,
} from "./geo/geoActionSimulation";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface EntityActionOverlayProps {
  entity: EntityDetail;
  actionEntityId?: string | null;
  reviewedOperationId?: string | null;
  projectId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  canUseActions?: boolean;
  onPreviewAction?: (simulation: GeoActionSimulation) => void;
  onCompareWorldSnapshot?: (snapshotId: string) => void;
  onReplaySpatialOutcome?: (run: OperationRunSummary) => void;
  onCompareSpatialOutcomes?: (runs: readonly OperationRunSummary[]) => void;
  initialOperationDriver?: string | null;
  initialParameters?: Record<string, string>;
}

interface ActionData {
  operations: EntityOperationType[];
  runs: OperationRunSummary[];
}

/**
 * One bounded decision surface for map actions. It composes the existing
 * operation runtime instead of introducing a map-only execution path: every
 * proposal, approval, edit, execution and cancellation still crosses the
 * ontology operation policy and audit boundary.
 */
export function EntityActionOverlay({
  entity,
  actionEntityId = null,
  reviewedOperationId = null,
  projectId,
  open,
  onOpenChange,
  canUseActions = false,
  onPreviewAction,
  onCompareWorldSnapshot,
  onReplaySpatialOutcome,
  onCompareSpatialOutcomes,
  initialOperationDriver = null,
  initialParameters = {},
}: EntityActionOverlayProps) {
  const { t: i18nT } = useI18n();
  const [data, setData] = useState<ActionData | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    Promise.all([
      getEntityOperations(actionEntityId ?? entity.id, controller.signal),
      getEntityOperationRuns(
        projectId,
        actionEntityId ?? entity.id,
        controller.signal,
      ),
    ])
      .then(([operations, runs]) => {
        setProblem(null);
        setData({ operations, runs });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        setProblem(
          error instanceof Error ? error.message : "Could not load actions.",
        );
      });
    return () => controller.abort();
  }, [actionEntityId, entity.id, open, projectId, refreshKey]);

  const refresh = () => setRefreshKey((value) => value + 1);
  const matchingRuns = useMemo(
    () =>
      reviewedOperationId
        ? (data?.runs ?? []).filter(
            (run) => run.operation_type_id === reviewedOperationId,
          )
        : (data?.runs ?? []),
    [data?.runs, reviewedOperationId],
  );
  const activeRuns = useMemo(
    () =>
      matchingRuns.filter((run) => isOpenRun(run.status)),
    [matchingRuns],
  );
  const history = useMemo(
    () =>
      matchingRuns.filter((run) =>
        ["succeeded", "failed", "cancelled"].includes(run.status),
      ),
    [matchingRuns],
  );
  const [selectedOperationId, setSelectedOperationId] = useState<string>("");

  const selectedOperation = reviewedOperationId
    ? data?.operations.find((operation) => operation.id === reviewedOperationId)
    : initialOperationDriver
      ? operationForDriver(data?.operations ?? [], initialOperationDriver)
      : (data?.operations.find(
          (operation) => operation.id === selectedOperationId,
        ) ?? data?.operations[0]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="grid max-h-[min(720px,calc(100vh-2rem))] grid-rows-[auto_minmax(0,1fr)_auto] gap-0 overflow-hidden p-0 sm:max-w-3xl">
        <DialogHeader className="border-b border-border px-4 py-3 pr-12">
          <DialogTitle className="truncate text-base">
            {reviewedOperationId && selectedOperation
              ? selectedOperation.display_name || selectedOperation.name
              : entity.canonical_name}
          </DialogTitle>
          <DialogDescription className="text-xs">
            {reviewedOperationId
              ? i18nT("Review this action for {value0}.", {
                  value0: entity.canonical_name,
                })
              : i18nT(
                  "Review and run governed actions without leaving the map.",
                )}
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 overflow-y-auto px-4 py-3">
          {problem ? (
            <div className="flex items-center gap-2 border border-red-500/40 bg-red-500/5 p-2 text-xs text-red-500">
              <IconAlertTriangle className="size-4 shrink-0" />
              <span>{problem}</span>
            </div>
          ) : null}

          {!canUseActions ? (
            <div className="mb-3 border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
              {i18nT(
                "Replay mode is read-only. Move the timeline to the live decision window to propose or preview an action.",
              )}
            </div>
          ) : null}

          {!data && !problem ? (
            <p className="py-8 text-center text-xs text-muted-foreground">
              {i18nT("Loading actions…")}
            </p>
          ) : null}

          {canUseActions && activeRuns.length > 0 ? (
            <OverlaySection title={i18nT("Needs attention")}>
              <div className="space-y-2">
                {activeRuns.map((run) =>
                  isAwaitingReview(run.status) ? (
                    <OperationReviewCard
                      key={run.id}
                      run={run}
                      onDone={refresh}
                    />
                  ) : (
                    <ActiveRunRow key={run.id} run={run} onDone={refresh} />
                  ),
                )}
              </div>
            </OverlaySection>
          ) : null}

          {canUseActions && reviewedOperationId && selectedOperation ? (
            <FocusedOperationSummary operation={selectedOperation} />
          ) : null}

          {canUseActions &&
          reviewedOperationId &&
          data &&
          !selectedOperation ? (
            <div className="border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
              {i18nT(
                "This action is no longer available in the current state.",
              )}
            </div>
          ) : null}

          {canUseActions &&
          data &&
          !reviewedOperationId &&
          !initialOperationDriver ? (
            <CourseOfActionComparison
              operations={data.operations}
              onPreview={
                onPreviewAction
                  ? (operationId) => {
                      const simulation = actionSimulationForOperation(
                        actionEntityId ?? entity.id,
                        data.operations,
                        operationId,
                      );
                      if (simulation) {
                        onOpenChange(false);
                        onPreviewAction(simulation);
                      }
                    }
                  : undefined
              }
            />
          ) : null}

          {canUseActions &&
          data &&
          initialOperationDriver &&
          !selectedOperation ? (
            <div className="border border-red-500/30 bg-red-500/5 px-3 py-2 text-xs text-red-500">
              {i18nT(
                "The governed selection action is not available for this entity.",
              )}
            </div>
          ) : null}

          <EntityActionHistory
            runs={history}
            projectId={projectId}
            onCompareWorldSnapshot={
              onCompareWorldSnapshot
                ? (snapshotId) => {
                    onOpenChange(false);
                    onCompareWorldSnapshot(snapshotId);
                  }
                : undefined
            }
            onReplaySpatialOutcome={
              onReplaySpatialOutcome
                ? (run) => {
                    onOpenChange(false);
                    onReplaySpatialOutcome(run);
                  }
                : undefined
            }
            onCompareSpatialOutcomes={
              onCompareSpatialOutcomes
                ? (runs) => {
                    onOpenChange(false);
                    onCompareSpatialOutcomes(runs);
                  }
                : undefined
            }
          />
        </div>

        <DialogFooter className="border-t border-border bg-background px-4 py-3 sm:items-end sm:justify-between">
          {reviewedOperationId ? (
            <span className="text-xs text-muted-foreground">
              {i18nT("Review the selected action before starting it.")}
            </span>
          ) : canUseActions &&
            data?.operations.length &&
            !initialOperationDriver ? (
            <div className="min-w-0 flex-1 sm:max-w-md">
              <label className="block text-caption font-semibold text-muted-foreground">
                {i18nT("Action")}
                <select
                  className="mt-1 h-8 w-full border border-input bg-background px-2 text-xs font-normal normal-case tracking-normal text-foreground"
                  value={selectedOperation?.id ?? ""}
                  onChange={(event) =>
                    setSelectedOperationId(event.target.value)
                  }
                >
                  {data.operations.map((operation) => (
                    <option key={operation.id} value={operation.id}>
                      {operation.display_name || operation.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          ) : !canUseActions ? (
            <span className="text-xs text-muted-foreground">
              {i18nT("Actions unavailable while replaying history.")}
            </span>
          ) : initialOperationDriver && selectedOperation ? (
            <span className="min-w-0 truncate text-xs text-muted-foreground">
              {selectedOperation.display_name || selectedOperation.name}
            </span>
          ) : (
            <span className="text-xs text-muted-foreground">
              {i18nT("No new actions are available in the current state.")}
            </span>
          )}
          {canUseActions && selectedOperation ? (
            <OperationProposal
              key={`${selectedOperation.id}:${JSON.stringify(initialParameters)}`}
              operation={selectedOperation}
              entityId={actionEntityId ?? entity.id}
              entityName={entity.canonical_name}
              fixedValues={initialParameters}
              onProposed={refresh}
            />
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function OverlaySection({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="mt-3 first:mt-0">
      <h3 className="mb-1.5 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </h3>
      {children}
    </section>
  );
}

function FocusedOperationSummary({
  operation,
}: {
  operation: EntityOperationType;
}) {
  const { t: i18nT } = useI18n();
  const course = courseOfAction(operation);
  return (
    <section className="border-y border-border py-3">
      <span className="text-caption font-semibold uppercase tracking-wide text-muted-foreground">
        {i18nT("Action to review")}
      </span>
      <h3 className="mt-1 text-sm font-semibold text-foreground">
        {operation.display_name || operation.name}
      </h3>
      {course?.objective || operation.description ? (
        <p className="mt-1 text-xs leading-5 text-muted-foreground">
          {course?.objective || operation.description}
        </p>
      ) : null}
      {course ? (
        <>
          <dl className="mt-3 grid grid-cols-2 border border-border text-xs sm:grid-cols-4">
            <SummaryFact
              label={defineSourceText("Time")}
              value={defineSourceText("{value0} min", {
                value0: course.durationMinutes,
              })}
            />
            <SummaryFact
              label={defineSourceText("Feasibility")}
              value={course.feasibility}
            />
            <SummaryFact
              label={defineSourceText("Risk")}
              value={course.expectedRisk}
            />
            <SummaryFact
              label={defineSourceText("Confidence")}
              value={`${Math.round(course.confidence * 100)}%`}
            />
          </dl>
          {course.resources.length ? (
            <p className="mt-2 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">
                {i18nT("Assigned:")}
              </span>
              {course.resources.map((resource) => resource.name).join(", ")}
            </p>
          ) : null}
          {course.assumptions.length ? (
            <details className="mt-2 text-xs text-muted-foreground">
              <summary className="cursor-pointer font-medium text-foreground">
                {i18nT("Assumptions ( {value0} )", {
                  value0: course.assumptions.length,
                })}
              </summary>
              <ul className="mt-1 list-disc space-y-1 pl-4">
                {course.assumptions.map((assumption) => (
                  <li key={assumption}>{assumption}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

function SummaryFact({ label, value }: { label: string; value: string }) {
  return (
    <div className="border-b border-r border-border p-2 last:border-r-0 sm:border-b-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 capitalize text-foreground">{value}</dd>
    </div>
  );
}
