/**
 * What the system noticed about this object, and what to do about it.
 *
 * The other end of the halo. An operator sees a ring on the map, clicks the
 * facility, and this is where the ring turns into a sentence: which rule
 * fired, what it tried, whether it worked, and the one action that would
 * resolve it. Without this the halo is a notification with no destination,
 * which is the failure mode of every alerting surface that gets ignored.
 *
 * Renders NOTHING when the object has no alerts, which is almost every object
 * on almost every map. A titled section that appears and disappears with the
 * selection is worse than one that arrives only when it has something to say
 * -- the same rule ``ObjectLifecycleSection`` follows, next to which this
 * sits.
 *
 * TWO ACTIONS, AND THEY ARE NOT ALTERNATIVES:
 *
 *   - The run is WAITING. Nothing is broken; the automation did its job and
 *     stopped at the approval it was told to stop at. One button APPROVES AND
 *     THEN EXECUTES -- two calls, in that order, because the runtime keeps them
 *     separate: `execute` on an unapproved run is refused with 403 "operation
 *     requires approval before execution", and `approve` alone leaves the run
 *     at `approved` without running it. A button offering to approve and run
 *     has to do both, or it does neither and reports a 403 nobody can act on.
 *   - The firing or its run FAILED. There is nothing to approve, so the panel
 *     offers the operations the runtime would accept for the state this object
 *     is in right now. That filter is the whole answer: the unfiltered list is
 *     every action defined for the type, which is a manual rather than a next
 *     step.
 */

import { useEffect, useState } from "react";
import { IconAlertTriangle } from "@tabler/icons-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { APPROVALS_REFRESH_EVENT } from "@/modules/approvals/events";
import {
  approveOperationRun,
  executeOperationRun,
} from "@/modules/approvals/api";
import {
  alertsForEntity,
  useGeoAlerts,
  type GeoAlert,
  type GeoAlertSeverity,
} from "@/modules/network-analysis/geo/useGeoAlerts";
import {
  getEntityOperations,
  needsParameters,
  operationsAdmittingState,
  proposeOperationRun,
  type EntityOperationType,
} from "./entityAttentionApi";
import { warnNotApplied } from "./notAppliedToast";
import { humanize } from "./operationsRuntimeFormat";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

/** Ring colour, restated as panel ink so a badge here reads as the same
 *  severity the halo drew. Tailwind classes rather than the layer's RGB
 *  because this is text on a surface, not a mark on a basemap. */
const SEVERITY_CLASS: Record<GeoAlertSeverity, string> = {
  info: "border-sky-500/50 text-sky-500",
  warning: "border-amber-500/50 text-amber-500",
  critical: "border-red-500/60 text-red-500",
};

/** What actually happened, in one line, without the operator having to know
 *  what a firing or a run is. */
function alertHeadline(alert: GeoAlert): string {
  if (alert.status === "failed") return defineSourceText("The pipeline could not act");
  if (alert.run_status === "failed") return defineSourceText("The action failed");
  if (alert.run_status === "pending_approval") return defineSourceText("Waiting for approval");
  if (alert.run_status === "pending_output_review") return defineSourceText("Waiting for review of the agent's result");
  if (alert.status === "skipped") return defineSourceText("The rule declined to act");
  if (alert.run_status) return defineSourceText("Action {value0}", { value0: humanize(alert.run_status) });
  return defineSourceText("The rule fired");
}

export function AttentionSection({
  entityId,
  projectId,
}: {
  entityId: string;
  /** Null on a surface with no project in hand; the alerts read is
   *  project-scoped, so there is nothing to ask for. */
  projectId: string | null;
}) {
  const { t: i18nT } = useI18n();
  const alertResult = useGeoAlerts({
    projectId: projectId ?? "",
    enabled: Boolean(projectId),
  });
  const alerts = alertsForEntity(alertResult, entityId);

  if (alertResult.failed) {
    return (
      <Section title={i18nT("Attention")}>
        <p className="flex items-center gap-1.5 text-muted-foreground">
          <IconAlertTriangle className="size-3 shrink-0" />
          {i18nT("Could not load this object's alerts.")}
        </p>
      </Section>
    );
  }
  // Loading renders nothing rather than a skeleton: the common answer is "no
  // alerts", and a placeholder that resolves to nothing on every selection is
  // a flash of a section that was never going to exist.
  if (alerts.length === 0) return null;

  return (
    <Section title={i18nT("Attention")}>
      <ul className="space-y-1.5">
        {alerts.map((alert) => (
          <AlertRow
            key={alert.id}
            alert={alert}
            entityId={entityId}
            onResolved={alertResult.refresh}
          />
        ))}
      </ul>
    </Section>
  );
}

function AlertRow({
  alert,
  entityId,
  onResolved,
}: {
  alert: GeoAlert;
  entityId: string;
  onResolved: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const waiting =
    alert.run_status === "pending_approval" && alert.operation_run_id;
  const broken = alert.status === "failed" || alert.run_status === "failed";

  const act = async (run: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await run();
      // The same signal every other approval surface uses, so the pending
      // badge and the lifecycle block beside this one refetch rather than
      // contradicting what just happened here.
      window.dispatchEvent(new Event(APPROVALS_REFRESH_EVENT));
      onResolved();
    } catch (error) {
      // Surfaced, never swallowed: an action that silently did nothing is how
      // an operator comes to believe an alert was handled.
      setProblem(error instanceof Error ? error.message : "The action failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="rounded border border-border p-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate font-medium text-foreground">
          {alertHeadline(alert)}
        </span>
        <Badge
          variant="outline"
          className={cn(
            "shrink-0 rounded-sm px-1 py-0 text-caption",
            SEVERITY_CLASS[alert.severity],
          )}
        >
          {alert.severity}
        </Badge>
      </div>
      <div className="mt-0.5 truncate text-caption text-muted-foreground">
        {alert.rule_name}
        {alert.created_at
          ? i18nT("· {value0}", {
              value0: new Date(alert.created_at).toLocaleDateString(
                getActiveLocale(),
              ),
            })
          : ""}
      </div>
      {alert.error || alert.run_error ? (
        <p className="mt-1 max-h-16 overflow-y-auto rounded bg-muted/40 p-1.5 text-caption text-foreground/80">
          {alert.error || alert.run_error}
        </p>
      ) : null}

      {waiting ? (
        <Button
          size="sm"
          variant="secondary"
          className="mt-1.5 h-6 px-2 text-caption"
          disabled={busy}
          onClick={() =>
            void act(async () => {
              const runId = alert.operation_run_id as string;
              // Approve THEN execute -- see the note at the top of this file.
              await approveOperationRun(runId);
              warnNotApplied(await executeOperationRun(runId));
            })
          }
        >
          {busy ? i18nT("Running…") : i18nT("Approve and run")}
        </Button>
      ) : null}

      {broken ? (
        <ResolvingOperations
          entityId={entityId}
          state={alert.state}
          busy={busy}
          onPropose={(operationTypeId) =>
            void act(() => proposeOperationRun(operationTypeId, entityId))
          }
        />
      ) : null}

      {problem ? (
        <p className="mt-1 text-caption text-red-500">{problem}</p>
      ) : null}
    </li>
  );
}

/**
 * The operations the runtime would accept for this object right now.
 *
 * Fetched only when something is broken, because that is the only case with
 * nothing to approve. A list loaded for every alert would be a request per
 * selection to answer a question most selections never ask.
 */
function ResolvingOperations({
  entityId,
  state,
  busy,
  onPropose,
}: {
  entityId: string;
  state: string | null;
  busy: boolean;
  onPropose: (operationTypeId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  // One state value stamped with the entity it describes, so "still loading"
  // is a mismatch rather than a synchronous reset inside the effect. Selecting
  // a different object is then loading again with no extra render, and a slow
  // response for a previous selection cannot land on this one. Same shape
  // ``ObjectLifecycleSection`` uses, for the same reasons.
  const [result, setResult] = useState<{
    entityId: string;
    operations: EntityOperationType[] | null;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getEntityOperations(entityId, controller.signal)
      .then((operations) => setResult({ entityId, operations }))
      .catch(() => {
        if (controller.signal.aborted) return;
        // A list that failed to load must not read as "nothing applies" --
        // that is a materially different and much more discouraging claim.
        setResult({ entityId, operations: null });
      });
    return () => controller.abort();
  }, [entityId]);

  if (result?.entityId !== entityId) return null;
  const operations = result.operations;
  if (!operations) {
    return (
      <p className="mt-1 text-caption text-muted-foreground">
        {i18nT("Could not load the actions available for this object.")}
      </p>
    );
  }

  const admitted = operationsAdmittingState(operations, state);
  if (admitted.length === 0) {
    // The most useful thing this block can say when it is empty, and the thing
    // an unfiltered list would have hidden inside a menu of inapplicable
    // actions.
    return (
      <p className="mt-1 text-caption text-muted-foreground">
        {state
          ? i18nT("No action is defined for an object in {value0}.", {
              value0: humanize(state),
            })
          : i18nT(
              "This object is not in a lifecycle state, so no action applies.",
            )}
      </p>
    );
  }

  return (
    <div className="mt-1.5">
      <div className="text-caption text-muted-foreground">
        {i18nT("Would resolve this")}
      </div>
      <ul className="mt-1 space-y-1">
        {admitted.map((operation) => {
          const blocked = needsParameters(operation);
          return (
            <li
              key={operation.id}
              className="flex items-baseline justify-between gap-2"
            >
              <span className="truncate text-caption text-foreground/90">
                {operation.display_name || operation.name}
              </span>
              {blocked ? (
                <span className="shrink-0 text-caption text-muted-foreground">
                  {i18nT("needs details")}
                </span>
              ) : (
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-5 shrink-0 px-1.5 text-caption"
                  disabled={busy}
                  onClick={() => onPropose(operation.id)}
                >
                  {i18nT("Start")}
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="mt-3 border-t border-border pt-2 text-xs">
      <h4 className="mb-1.5 text-caption font-semibold text-muted-foreground">
        {title}
      </h4>
      {children}
    </section>
  );
}
