import {
  IconChecks,
  IconCircleCheck,
  IconRefresh,
  IconShield,
  IconShieldCheck,
  IconShieldX,
} from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";
import { SkeletonDetail } from "@/components/ui/skeleton-patterns";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { formatDateTime } from "@/lib/format";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { messageOf, type AccessContext } from "@/modules/admin/dataAccess/api";
import { isInFlight } from "@/modules/admin/dataAccess/jobStatus";
import {
  acceptDrift,
  readChecks,
  runChecks,
  type AcceptItem,
  type CheckResult,
  type RoutineChange,
  type CheckState,
} from "./checksApi";
import { groupDrift, type DriftGroup } from "./driftGroups";
import { DriftList } from "./PersonaDrift";
import { ViolationList } from "./PersonaViolations";
import { CheckRecordsContext } from "./checkRecord";
import { PERSONA_CHECK_CHANGED_EVENT } from "./unapprovedChanges";
import { PersonaTable } from "./PersonaTable";
import { PersonaChip, ToneDisc } from "./personaCheckParts";
import type { KindOf } from "./personaCheckText";

const POLL_MS = 2000;

const busy = (state: CheckState | null) => isInFlight(state?.pending?.status);

/**
 * Persona checks: every saved persona held to its expectations and to what was
 * accepted for it, checked whenever access moves, after deploys and daily.
 */
export function PersonaChecks({
  context,
  editable,
}: {
  context: AccessContext;
  editable: boolean;
}) {
  const [pollMs, setPollMs] = useState<number | null>(null);
  const [actError, setActError] = useState("");
  const [acting, setActing] = useState(false);
  const {
    data: state,
    error: readError,
    reload,
  } = usePolledFetch(
    `persona-checks:${context.projectId}`,
    () => readChecks(context),
    pollMs,
  );
  // Poll only while a check is queued or running.
  const nextPoll = busy(state) ? POLL_MS : null;
  if (nextPoll !== pollMs) setPollMs(nextPoll);
  const error = actError || readError || "";
  const result = state?.result ?? null;
  const changes = useMemo(() => groupDrift(result?.drift ?? []), [result]);
  const confirmingChanges = useMemo(
    () => groupDrift(result?.confirming?.drift ?? []),
    [result],
  );
  const records = useMemo(
    () => ({ projectId: context.projectId, records: state?.records ?? {} }),
    [context.projectId, state?.records],
  );

  // The tab label and admin navigation count these changes; tell them when the
  // check moves (a new run or an accept), not when it is first read.
  const version = state ? `${state.fingerprint}|${state.checked_at}` : null;
  const seenVersion = useRef<string | null>(null);
  useEffect(() => {
    if (version === null) return;
    const previous = seenVersion.current;
    seenVersion.current = version;
    if (previous !== null && previous !== version)
      window.dispatchEvent(new Event(PERSONA_CHECK_CHANGED_EVENT));
  }, [version]);

  const act = (run: () => Promise<unknown>) => {
    setActing(true);
    setActError("");
    run()
      .then(reload)
      .catch((e) => setActError(messageOf(e)))
      .finally(() => setActing(false));
  };

  if (!state)
    return error ? (
      <div className="p-6">
        <ErrorNote>{error}</ErrorNote>
      </div>
    ) : (
      <SkeletonDetail label={i18nT("Loading persona checks")} />
    );

  const checking = busy(state);
  return (
    <div className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-6">
      <CheckSummary
        state={state}
        checking={checking}
        changes={changes.length}
        confirming={
          confirmingChanges.length +
          (result?.confirming?.violations.length ?? 0)
        }
        error={error}
        actions={
          <>
            {editable && state.status === "failing" && changes.length ? (
              <Button
                size="sm"
                variant="outline"
                disabled={acting || checking}
                onClick={() =>
                  act(() => acceptDrift(context, state.fingerprint ?? ""))
                }
              >
                <IconChecks size={16} />
                {i18nT("Accept all changes")}
              </Button>
            ) : null}
            <Button
              size="sm"
              disabled={acting || checking}
              onClick={() => act(() => runChecks(context))}
            >
              <IconRefresh
                size={16}
                className={checking ? "animate-spin" : undefined}
              />
              {i18nT("Check now")}
            </Button>
          </>
        }
      />
      {result ? (
        <CheckRecordsContext.Provider value={records}>
          <CheckFindings
            result={result}
            changes={changes}
            confirmingChanges={confirmingChanges}
            context={context}
            editable={editable}
            onSaved={reload}
            accept={
              editable && state.fingerprint && !checking
                ? (items) =>
                    act(() =>
                      acceptDrift(context, state.fingerprint ?? "", items),
                    )
                : null
            }
            acting={acting}
            confirmAfterSeconds={state.confirm_after_seconds}
          />
        </CheckRecordsContext.Provider>
      ) : null}
    </div>
  );
}

const STATUS = {
  passing: {
    Icon: IconShieldCheck,
    tone: "good",
    label: () => i18nT("Passing"),
  },
  failing: { Icon: IconShieldX, tone: "danger", label: () => i18nT("Failing") },
  none: {
    Icon: IconShield,
    tone: "neutral",
    label: () => i18nT("Not checked yet"),
  },
} as const;

function CheckSummary({
  state,
  checking,
  changes,
  confirming,
  error,
  actions,
}: {
  state: CheckState;
  checking: boolean;
  changes: number;
  confirming: number;
  error: string;
  actions: ReactNode;
}) {
  const when = state.checked_at ? formatDateTime(state.checked_at) : null;
  const result = state.result;
  const { Icon, tone, label } = STATUS[state.status ?? "none"];
  return (
    <section className="min-w-0 rounded-xl border bg-background">
      <div className="flex flex-wrap items-start gap-4 p-4">
        <ToneDisc tone={tone} className="size-11">
          <Icon size={22} />
        </ToneDisc>
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-heading font-medium">
              {i18nT("Persona checks")}
            </h2>
            <Pill tone={tone}>{label()}</Pill>
            {confirming > 0 ? (
              <Pill tone="warn">
                {i18nT(
                  "{count, plural, one {# change} other {# changes}} being confirmed",
                  { count: confirming },
                )}
              </Pill>
            ) : null}
            {checking ? <Pill tone="accent">{i18nT("Checking")}</Pill> : null}
          </div>
          {when ? (
            <p className="text-label text-muted-foreground">
              {i18nT("Last checked {when}, {why}.", {
                when,
                why: triggerText(state.trigger),
              })}
            </p>
          ) : null}
          <p className="max-w-3xl text-label text-muted-foreground">
            {i18nT(
              "Each saved persona is checked whenever access changes, after every release, and once a day. A check fails when a persona breaks an expectation, or when what it opens changed in a way no approved change or ordinary data update explains.",
            )}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {actions}
        </div>
      </div>
      {result ? (
        <dl className="grid grid-cols-2 border-t border-border/60 sm:grid-cols-4">
          <Stat label={i18nT("Personas")} value={result.personas.length} />
          <Stat
            label={i18nT("Unapproved changes")}
            value={changes}
            tone="warn"
          />
          <Stat
            label={i18nT("Broken expectations")}
            value={result.violations.length}
            tone="danger"
          />
          <Stat
            label={i18nT("Being confirmed")}
            value={confirming}
            tone="warn"
          />
        </dl>
      ) : null}
      {state.waiting_for_access ||
      state.pending?.status === "failed" ||
      error ? (
        <div className="flex flex-col gap-2 border-t border-border/60 p-4">
          {state.waiting_for_access ? (
            <p className="text-label text-muted-foreground">
              {i18nT(
                "Access is still being applied. The next check runs once it finishes.",
              )}
            </p>
          ) : null}
          {state.pending?.status === "failed" ? (
            <ErrorNote>
              {i18nT("The last check did not finish: {error}", {
                error: state.pending.error ?? "",
              })}
            </ErrorNote>
          ) : null}
          <ErrorNote>{error}</ErrorNote>
        </div>
      ) : null}
    </section>
  );
}

/** A count in the summary strip, tinted only when it is not zero. */
function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: "warn" | "danger";
}) {
  return (
    <div className="flex flex-col gap-0.5 border-border/60 px-4 py-3 [&:not(:first-child)]:border-l max-sm:[&:nth-child(3)]:border-l-0 max-sm:[&:nth-child(n+3)]:border-t">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd
        className={cn(
          "text-title font-medium tabular-nums",
          value > 0 && tone === "warn" && "text-amber-700 dark:text-amber-400",
          value > 0 && tone === "danger" && "text-destructive",
        )}
      >
        {value}
      </dd>
    </div>
  );
}

function triggerText(trigger: string | null | undefined): string {
  switch (trigger) {
    case "access_changed":
      return i18nT("after access changed");
    case "deploy":
      return i18nT("after a release");
    case "expectations_changed":
      return i18nT("after expectations changed");
    case "manual":
      return i18nT("on request");
    case "confirm":
      return i18nT("to confirm what an earlier check found");
    default:
      return i18nT("on the daily schedule");
  }
}

function SectionTitle({ title, count }: { title: string; count: number }) {
  return (
    <span className="inline-flex items-center gap-2">
      {title}
      <Pill>{count}</Pill>
    </span>
  );
}

/** What confirmed data moved by itself this week. Nothing here waits for anybody. */
function RoutineChanges({
  items,
  kindOf,
}: {
  items: RoutineChange[];
  kindOf: KindOf;
}) {
  if (items.length === 0) return null;
  return (
    <Section
      title={i18nT("Kept up to date by confirmed data")}
      description={i18nT(
        "Ordinary changes in the last 7 days from data you already trust. Nothing to approve. Unusually large changes, and any nothing explains, are listed above and wait for a person.",
      )}
      flush
    >
      <ul className="flex flex-col divide-y divide-border/60">
        {items.map((item) => (
          <li
            key={`${item.persona_id}:${item.group}:${item.at}`}
            className="flex items-center gap-3 px-4 py-2.5"
          >
            <PersonaChip label={item.persona} />
            <span className="min-w-0 text-meta text-muted-foreground">
              {[
                item.gained > 0
                  ? i18nT("{count} more {kind}", {
                      count: item.gained,
                      kind: kindOf(item.group, item.gained),
                    })
                  : null,
                item.lost > 0
                  ? i18nT("{count} fewer {kind}", {
                      count: item.lost,
                      kind: kindOf(item.group, item.lost),
                    })
                  : null,
                item.sources.length > 0
                  ? i18nT("from {source}", { source: item.sources.join(", ") })
                  : null,
              ]
                .filter(Boolean)
                .join(", ")}
            </span>
            <time
              dateTime={item.at}
              className="ml-auto shrink-0 text-meta text-muted-foreground"
            >
              {formatDateTime(item.at)}
            </time>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function CheckFindings({
  result,
  changes,
  confirmingChanges,
  context,
  editable,
  onSaved,
  accept,
  acting,
  confirmAfterSeconds,
}: {
  result: CheckResult;
  changes: DriftGroup[];
  confirmingChanges: DriftGroup[];
  context: AccessContext;
  editable: boolean;
  onSaved: () => void;
  accept: ((items: AcceptItem[]) => void) | null;
  acting: boolean;
  confirmAfterSeconds: number;
}) {
  const groups = new Map(result.groups.map((group) => [group.key, group]));
  const kindOf: KindOf = (key, count) => {
    const group = groups.get(key);
    if (count === 1) return group?.singular ?? i18nT("record");
    return group?.plural ?? i18nT("records");
  };
  const confirmingViolations = result.confirming?.violations ?? [];
  return (
    <>
      {result.violations.length > 0 ? (
        <Section
          title={
            <SectionTitle
              title={i18nT("Broken expectations")}
              count={result.violations.length}
            />
          }
          description={i18nT(
            "Accepting changes never clears these. Fix the access, or change the expectation.",
          )}
          flush
        >
          <ViolationList
            items={result.violations}
            result={result}
            kindOf={kindOf}
          />
        </Section>
      ) : null}
      {changes.length > 0 ? (
        <Section
          title={
            <SectionTitle
              title={i18nT("Changes nobody approved")}
              count={changes.length}
            />
          }
          description={i18nT(
            "What these personas can open changed since it was last accepted, and no approved access change explains it. Each record says why. Accept a change if it is right, or fix the access or data behind it.",
          )}
          flush
        >
          <DriftList
            changes={changes}
            result={result}
            kindOf={kindOf}
            accept={accept}
            acting={acting}
          />
        </Section>
      ) : null}
      {confirmingChanges.length > 0 || confirmingViolations.length > 0 ? (
        <Section
          title={i18nT("Being confirmed")}
          description={i18nT(
            "Seen in one check only. Access may still have been applying, so each is checked again {minutes, plural, one {# minute} other {# minutes}} after it was first seen. Only what is still there then fails the check.",
            { minutes: Math.max(1, Math.round(confirmAfterSeconds / 60)) },
          )}
          flush
        >
          <ViolationList
            items={confirmingViolations}
            result={result}
            kindOf={kindOf}
          />
          <DriftList
            changes={confirmingChanges}
            result={result}
            kindOf={kindOf}
            accept={null}
            acting={acting}
          />
        </Section>
      ) : null}
      {result.explained.length > 0 ? (
        <Section
          title={i18nT("Explained by approved changes")}
          description={i18nT(
            "These moved because a person approved an access change. They are accepted.",
          )}
          flush
        >
          <ul className="flex flex-col divide-y divide-border/60">
            {result.explained.map((item) => (
              <li
                key={`${item.persona_id}:${item.group}`}
                className="flex items-center gap-3 px-4 py-2.5"
              >
                <IconCircleCheck
                  size={18}
                  aria-hidden
                  className="shrink-0 text-emerald-600 dark:text-emerald-400"
                />
                <PersonaChip label={item.persona} />
                <span className="min-w-0 text-meta text-muted-foreground">
                  {i18nT(
                    "{gained} more, {lost} fewer {kind}, from “{change}”.",
                    {
                      gained: item.gained,
                      lost: item.lost,
                      kind: kindOf(item.group, 2),
                      change: item.change_title,
                    },
                  )}
                </span>
              </li>
            ))}
          </ul>
        </Section>
      ) : null}
      <RoutineChanges items={result.routine ?? []} kindOf={kindOf} />
      <PersonaTable
        result={result}
        context={context}
        editable={editable}
        onSaved={onSaved}
      />
    </>
  );
}
