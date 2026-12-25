import { useEffect, useState } from "react";
import { IconAlertTriangle, IconClockPause } from "@tabler/icons-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { APPROVALS_REFRESH_EVENT } from "@/modules/approvals/events";
import {
  approveOperationRun,
  executeOperationRun,
} from "@/modules/approvals/api";
import { warnNotApplied } from "./notAppliedToast";
import { humanize } from "./operationsRuntimeFormat";
import {
  formatDuration,
  formatUntil,
  getObjectLifecycle,
  type ObjectLifecycle,
  type ObjectLifecycleWatch,
} from "./objectLifecycleApi";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

/**
 * Where this object is, what is waiting on it, and how it got here.
 *
 * The operational surfaces are organized per mechanism: a rules list, a runs
 * list, a state column. The question an operator actually asks is per object
 * ("why is this prospect stuck?"), and answering it meant opening those
 * screens and joining them by eye. This is that join.
 *
 * Renders nothing at all until it knows the object is in a lifecycle. Most
 * entities in the graph are not, and a titled section that appears and then
 * vanishes on every selection is worse than one that arrives when it has
 * something to say.
 */
export function ObjectLifecycleSection({
  entityId,
  refreshKey,
}: {
  entityId: string;
  /**
   * Bumped by the host when it reloads the object. Without it this block
   * keeps showing the state and pending count from before an approval was
   * decided, contradicting the pane it sits in.
   */
  refreshKey?: number;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // One state value stamped with the entity it describes, so "still loading"
  // is derived from a mismatch rather than set synchronously in the effect.
  // Selecting a different entity is then loading again with no extra render,
  // and a slow response for a previous selection cannot land on this one.
  const [result, setResult] = useState<{
    entityId: string;
    lifecycle: ObjectLifecycle | null;
    failed: boolean;
  } | null>(null);
  // Approving a run elsewhere on the page changes this object's pending list
  // and can change its state, so the same signal the approvals surfaces use
  // refetches this one.
  const [approvalTick, setApprovalTick] = useState(0);

  useEffect(() => {
    const bump = () => setApprovalTick((current) => current + 1);
    window.addEventListener(APPROVALS_REFRESH_EVENT, bump);
    return () => window.removeEventListener(APPROVALS_REFRESH_EVENT, bump);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    getObjectLifecycle(entityId, controller.signal)
      .then((lifecycle) => setResult({ entityId, lifecycle, failed: false }))
      .catch(() => {
        if (controller.signal.aborted) return;
        // A lifecycle that failed to load must not read as "nothing is
        // watching this object" -- that is a materially different claim.
        setResult({ entityId, lifecycle: null, failed: true });
      });
    return () => controller.abort();
  }, [entityId, refreshKey, approvalTick]);

  const loading = result?.entityId !== entityId;
  if (loading) return null;

  if (result.failed) {
    return (
      <Section title={i18nT("Lifecycle")}>
        <p className="flex items-center gap-1.5 text-muted-foreground">
          <IconAlertTriangle className="size-3 shrink-0" />
          {i18nT("Could not load this object's lifecycle.")}
        </p>
      </Section>
    );
  }

  // Not every entity is in a lifecycle, and most are not.
  const lifecycle = result.lifecycle;
  if (!lifecycle?.now) return null;

  const { now, next, history, pending } = lifecycle;
  const stateLabel = now.state_display_name || now.state;
  const watching = next.filter((watch) => watch.watching_now);

  return (
    <Section title={i18nT("Lifecycle")}>
      <div className="rounded border border-border bg-muted/25 p-2">
        <div className="flex items-center gap-1.5">
          <Badge variant="secondary" className="rounded-sm">
            {stateLabel}
          </Badge>
          {i18nRich("<tag0> for {value0} </tag0>", {
            value0: formatDuration(now.dwell_seconds),
            tag0: (chunks) => (
              <span className="text-muted-foreground">{chunks}</span>
            ),
          })}
        </div>
        {now.previous_state ? (
          <div className="mt-1 text-caption text-muted-foreground">
            {i18nRich("from {value0}", {
              value0: now.previous_state_display_name || now.previous_state,
            })}
          </div>
        ) : null}
      </div>

      {pending.length > 0 ? (
        <div className="mt-2 rounded border border-amber-500/40 bg-amber-500/10 p-2">
          <div className="font-medium text-foreground">
            {i18nT(
              "{count, plural, one {# operation waiting} other {# operations waiting}}",
              {
                count: pending.length,
              },
            )}
          </div>
          <ul className="mt-1 space-y-1">
            {pending.map((run) => (
              <PendingRunRow key={run.id} run={run} />
            ))}
          </ul>
        </div>
      ) : null}

      <SubHeading>{i18nT("Next")}</SubHeading>
      {next.length === 0 ? (
        <Parked>
          {i18nT("No rules are configured for this object type.")}
        </Parked>
      ) : watching.length === 0 ? (
        // The most useful thing this view can say, and the thing that was
        // impossible to determine before it existed.
        <Parked>
          {i18nRich(
            "Nothing is watching this object. It will stay in {value0} until someone acts.",
            { value0: stateLabel },
          )}
        </Parked>
      ) : null}
      <ul className="mt-1 space-y-1">
        {next.map((watch) => (
          <WatchRow key={watch.rule_id} watch={watch} />
        ))}
      </ul>

      <SubHeading>{i18nT("History")}</SubHeading>
      <ol className="mt-1 space-y-1">
        {history.transitions.map((transition, index) => (
          <li
            key={`${transition.entered_at}-${index}`}
            className="flex items-baseline justify-between gap-2"
          >
            <span className="truncate">
              {/* State labels match the badge above ("Needs review", not "New").
                  The spaces are explicit: JSX drops whitespace between elements. */}
              {transition.from_state ? (
                <span className="text-muted-foreground">
                  {transition.from_state_display_name ?? transition.from_state}{" "}
                  {i18nT("to")}{" "}
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {i18nT("entered")}{" "}
                </span>
              )}
              <span className="text-foreground">
                {transition.to_state_display_name}
              </span>
            </span>
            <span className="shrink-0 text-caption text-muted-foreground">
              {new Date(transition.entered_at).toLocaleDateString(
                getActiveLocale(),
              )}
            </span>
          </li>
        ))}
      </ol>
      {history.has_more ? (
        <div className="mt-1 text-caption text-muted-foreground">
          {i18nT("Earlier transitions not shown.")}
        </div>
      ) : null}
    </Section>
  );
}

function PendingRunRow({ run }: { run: ObjectLifecycle["pending"][number] }) {
  const { t: i18nT } = useI18n();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const action =
    run.status === "approved"
      ? "Run now"
      : run.status === "pending_approval"
        ? "Approve and run"
        : null;

  const execute = async () => {
    setBusy(true);
    setProblem(null);
    try {
      if (run.status === "pending_approval") await approveOperationRun(run.id);
      warnNotApplied(await executeOperationRun(run.id));
      window.dispatchEvent(new Event(APPROVALS_REFRESH_EVENT));
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The action failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex flex-wrap items-center justify-between gap-1 rounded border border-amber-500/30 bg-background/55 px-1.5 py-1">
      <span className="min-w-0">
        <span className="block truncate text-caption font-medium text-foreground">
          {run.operation_display_name}
        </span>
        <span className="block text-caption text-muted-foreground">
          {humanize(run.status)}
        </span>
      </span>
      {action ? (
        <Button
          type="button"
          size="sm"
          variant="secondary"
          className="h-6 px-2 text-caption"
          disabled={busy}
          onClick={() => void execute()}
        >
          {busy ? i18nT("Running…") : action}
        </Button>
      ) : (
        <span className="text-caption text-muted-foreground">
          {run.status === "executing"
            ? i18nT("Execution in progress")
            : run.status === "pending_output_review"
              ? i18nT("Agent result waiting for review")
              : i18nT("No action available")}
        </span>
      )}
      {problem ? (
        <p className="w-full text-caption text-red-500">{problem}</p>
      ) : null}
    </li>
  );
}

function WatchRow({ watch }: { watch: ObjectLifecycleWatch }) {
  const { t: i18nT } = useI18n();
  const until = watch.fires_at ? formatUntil(watch.fires_at) : "";
  return (
    <li
      className={cn(
        "rounded border border-border p-1.5",
        watch.watching_now ? "bg-transparent" : "bg-muted/20",
      )}
    >
      <div className="flex items-baseline justify-between gap-2">
        <span
          className={cn(
            "truncate font-medium",
            watch.watching_now ? "text-foreground" : "text-muted-foreground",
          )}
        >
          {watch.name}
        </span>
        {until ? (
          <span className="shrink-0 text-caption text-muted-foreground">
            {until}
          </span>
        ) : null}
      </div>
      <div className="mt-0.5 flex items-center gap-1.5 text-caption text-muted-foreground">
        {!watch.enabled ? (
          <Badge
            variant="outline"
            className="rounded-sm px-1 py-0 text-caption"
          >
            {i18nT("off")}
          </Badge>
        ) : null}
        <span className="truncate">{watch.reason}</span>
      </div>
    </li>
  );
}

function Parked({ children }: { children: React.ReactNode }) {
  return (
    <p className="mt-1 flex items-start gap-1.5 text-muted-foreground">
      <IconClockPause className="mt-0.5 size-3 shrink-0" />
      <span>{children}</span>
    </p>
  );
}

function SubHeading({ children }: { children: React.ReactNode }) {
  return (
    <div className="mt-2.5 text-caption text-muted-foreground">{children}</div>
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
