import { IconCheck, IconClock, IconPlayerPlay } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";

import {
  isOpenRun,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import { runPersonName } from "@/modules/approvals/operationReview";
import { Button } from "@/components/ui/button";
import {
  getEntityOperationRuns,
  getEntityOperations,
  type EntityOperationType,
} from "@/modules/operations/entityAttentionApi";
import { humanize } from "@/modules/operations/operationsRuntimeFormat";
import { courseOfAction } from "./courseOfAction";
import { EntityActionHistory } from "./EntityActionHistory";
import {
  actionSimulationForOperation,
  type GeoActionSimulation,
} from "./geo/geoActionSimulation";
import { useI18n } from "@/lib/i18n";

interface EntityOperationsRailProps {
  entityId: string;
  projectId: string;
  onReview: (operationId: string) => void;
  onPreview?: (simulation: GeoActionSimulation) => void;
  onCompareWorldSnapshot?: (snapshotId: string) => void;
  onReplaySpatialOutcome?: (run: OperationRunSummary) => void;
  onCompareSpatialOutcomes?: (runs: readonly OperationRunSummary[]) => void;
}

interface OperationsData {
  operations: EntityOperationType[];
  runs: OperationRunSummary[];
}

export function EntityOperationsRail({
  entityId,
  projectId,
  onReview,
  onPreview,
  onCompareWorldSnapshot,
  onReplaySpatialOutcome,
  onCompareSpatialOutcomes,
}: EntityOperationsRailProps) {
  const { t: i18nT } = useI18n();
  const [data, setData] = useState<OperationsData | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      getEntityOperations(entityId, controller.signal),
      getEntityOperationRuns(projectId, entityId, controller.signal),
    ])
      .then(([operations, runs]) => {
        if (!controller.signal.aborted) setData({ operations, runs });
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setProblem(
            error instanceof Error ? error.message : "Could not load actions.",
          );
        }
      });
    return () => controller.abort();
  }, [entityId, projectId]);

  const activeRuns = useMemo(
    () =>
      (data?.runs ?? []).filter((run) => isOpenRun(run.status)),
    [data?.runs],
  );
  const outcomes = useMemo(
    () =>
      (data?.runs ?? []).filter((run) =>
        ["succeeded", "failed", "cancelled"].includes(run.status),
      ),
    [data?.runs],
  );

  if (problem) {
    return (
      <div className="border border-destructive/40 bg-destructive/5 p-2 text-xs text-destructive">
        {problem}
      </div>
    );
  }
  if (!data) {
    return (
      <p className="py-8 text-center text-xs text-muted-foreground">
        {i18nT("Loading actions…")}
      </p>
    );
  }

  return (
    <div className="space-y-3">
      <section>
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <h4 className="text-caption font-semibold text-muted-foreground">
            {i18nT("Available now")}
          </h4>
          <span className="text-caption text-emerald-500">{i18nT("Live")}</span>
        </div>
        {data.operations.length ? (
          <div className="divide-y divide-border border-y border-border">
            {data.operations.map((operation) => (
              <OperationRow
                key={operation.id}
                operation={operation}
                entityId={entityId}
                operations={data.operations}
                onPreview={onPreview}
                onReview={onReview}
              />
            ))}
          </div>
        ) : (
          <p className="border-y border-border py-2 text-xs text-muted-foreground">
            {i18nT(
              "No actions are valid for this entity in its current state.",
            )}
          </p>
        )}
      </section>

      {activeRuns.length ? (
        <section>
          <h4 className="mb-1.5 text-caption font-semibold text-muted-foreground">
            {i18nT("In progress")}
          </h4>
          <div className="divide-y divide-border border-y border-border">
            {activeRuns.map((run) => (
              <RunRow key={run.id} run={run} />
            ))}
          </div>
        </section>
      ) : null}

      {outcomes.length ? (
        <EntityActionHistory
          runs={outcomes}
          projectId={projectId}
          onCompareWorldSnapshot={onCompareWorldSnapshot}
          onReplaySpatialOutcome={onReplaySpatialOutcome}
          onCompareSpatialOutcomes={onCompareSpatialOutcomes}
        />
      ) : null}
    </div>
  );
}

function OperationRow({
  operation,
  entityId,
  operations,
  onPreview,
  onReview,
}: {
  operation: EntityOperationType;
  entityId: string;
  operations: EntityOperationType[];
  onPreview?: (simulation: GeoActionSimulation) => void;
  onReview: (operationId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const course = courseOfAction(operation);
  const simulation = actionSimulationForOperation(
    entityId,
    operations,
    operation.id,
  );
  return (
    <div className="py-2">
      <div className="font-medium text-foreground">
        {operation.display_name || operation.name}
      </div>
      {course?.objective || operation.description ? (
        <p className="mt-0.5 line-clamp-3 leading-4 text-muted-foreground">
          {course?.objective || operation.description}
        </p>
      ) : null}
      {course ? (
        <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1 text-caption text-muted-foreground">
          {i18nRich(
            "<tag0>{value0} min</tag0> <tag1>{value1} risk</tag1> <tag2>{value2} % confidence</tag2> <tag3>{value3}</tag3>",
            {
              value0: course.durationMinutes,
              tag0: (chunks) => <span>{chunks}</span>,
              value1: course.expectedRisk,
              tag1: (chunks) => <span className="capitalize">{chunks}</span>,
              value2: Math.round(course.confidence * 100),
              tag2: (chunks) => <span>{chunks}</span>,
              value3: course.feasibility,
              tag3: (chunks) => <span className="capitalize">{chunks}</span>,
            },
          )}
        </div>
      ) : null}
      <div className="mt-2 flex gap-1.5">
        {simulation && onPreview ? (
          <Button
            type="button"
            size="xs"
            variant="outline"
            className="flex-1"
            onClick={() => onPreview(simulation)}
          >
            <IconPlayerPlay className="size-3" />
            {i18nRich("Preview")}
          </Button>
        ) : null}
        <Button
          type="button"
          size="xs"
          className="flex-1"
          onClick={() => onReview(operation.id)}
        >
          {i18nT("Review")}
        </Button>
      </div>
    </div>
  );
}

function RunRow({ run }: { run: OperationRunSummary }) {
  const { t: i18nT } = useI18n();
  const complete = run.status === "succeeded";
  const personName = runPersonName(run);
  return (
    <div className="flex items-start gap-2 py-2 text-xs">
      {complete ? (
        <IconCheck className="mt-0.5 size-3.5 shrink-0 text-emerald-500" />
      ) : (
        <IconClock className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
      )}
      <div className="min-w-0 flex-1">
        <div className="truncate font-medium text-foreground">
          {run.operation_display_name ??
            run.operation_name ??
            i18nT("Operation")}
        </div>
        <div className="truncate text-caption text-muted-foreground">
          {personName
            ? i18nT("{value0} · {value1}", {
                value0: humanize(run.status),
                value1: personName,
              })
            : humanize(run.status)}
        </div>
      </div>
    </div>
  );
}
