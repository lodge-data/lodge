import { useMemo, useState } from "react";
import { IconChevronRight } from "@tabler/icons-react";

import { cn } from "@/lib/utils";

import type { ManagedPipelineDefinition, ManagedPipelineRunRead } from "./api";
import { formatElapsed, numberCount } from "./pipelineRunUi";
import { InspectorStatusPill } from "./inspectors/Inspector";
import {
  groupRepeatedFailures,
  runMatchesStatusFilter,
  type RunHistoryGroup,
  type RunStatusFilter,
} from "./pipelineRunHistoryModel";
import { RunVersionLabel } from "./PipelineRunFacts";
import { useRunTriggerLabel, type PersonName } from "./useRunTriggerLabel";
import { withheldRunText } from "./runWithheldText";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";
import { safeErrorMessage } from "@/lib/errorDisplay";

const ALL_TRIGGERS = "__all__";

export function PipelineHistoryPane({
  runs,
  definition,
  personName,
  onPick,
}: {
  runs: ManagedPipelineRunRead[] | null;
  definition: Pick<ManagedPipelineDefinition, "active_version" | "triggers">;
  personName: PersonName;
  onPick: (runId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const triggerLabel = useRunTriggerLabel(definition, personName);
  const [statusFilter, setStatusFilter] = useState<RunStatusFilter>("all");
  const [triggerFilter, setTriggerFilter] = useState<string>(ALL_TRIGGERS);

  const triggerOptions = useMemo(
    () => [...new Set((runs ?? []).map(triggerLabel))].sort(),
    [runs, triggerLabel],
  );
  const groups = useMemo(
    () =>
      groupRepeatedFailures(
        (runs ?? []).filter(
          (run) =>
            runMatchesStatusFilter(run, statusFilter) &&
            (triggerFilter === ALL_TRIGGERS ||
              triggerLabel(run) === triggerFilter),
        ),
      ),
    [runs, statusFilter, triggerFilter, triggerLabel],
  );

  if (!runs) {
    return (
      <div className="text-sm text-muted-foreground">
        {i18nT("Loading runs...")}
      </div>
    );
  }
  if (runs.length === 0) {
    return (
      <div className="rounded border border-dashed border-border bg-muted/30 p-6 text-sm text-muted-foreground">
        {i18nT("No runs yet for this pipeline.")}
      </div>
    );
  }
  const shown = groups.reduce((sum, group) => sum + 1 + group.repeats.length, 0);
  return (
    <div className="space-y-2">
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
        <select
          aria-label={i18nT("Filter runs by status")}
          value={statusFilter}
          onChange={(event) =>
            setStatusFilter(event.target.value as RunStatusFilter)
          }
          className="h-7 rounded border border-input bg-background px-2 text-xs"
        >
          <option value="all">{i18nT("All statuses")}</option>
          <option value="succeeded">{i18nT("Succeeded")}</option>
          <option value="failed">{i18nT("Failed or blocked")}</option>
          <option value="running">{i18nT("In progress")}</option>
          <option value="cancelled">{i18nT("Cancelled")}</option>
        </select>
        <select
          aria-label={i18nT("Filter runs by what started them")}
          value={triggerFilter}
          onChange={(event) => setTriggerFilter(event.target.value)}
          className="h-7 min-w-0 max-w-[16rem] truncate rounded border border-input bg-background px-2 text-xs"
        >
          <option value={ALL_TRIGGERS}>{i18nT("All triggers")}</option>
          {triggerOptions.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
        <span className="ml-auto text-muted-foreground">
          {shown === runs.length
            ? i18nT("{count, plural, one {# run} other {# runs}}", {
                count: runs.length,
              })
            : i18nT(
                "{shown} of {count, plural, one {# run} other {# runs}}",
                { shown, count: runs.length },
              )}
        </span>
      </div>
      {groups.length === 0 ? (
        <div className="rounded border border-dashed border-border p-4 text-sm text-muted-foreground">
          {i18nT("No runs match these filters.")}
        </div>
      ) : (
        <ul className="space-y-2">
          {groups.map((group) => (
            <HistoryGroupRow
              key={group.run.id}
              group={group}
              activeVersion={definition.active_version}
              triggerLabel={triggerLabel}
              onPick={onPick}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function HistoryGroupRow({
  group,
  activeVersion,
  triggerLabel,
  onPick,
}: {
  group: RunHistoryGroup;
  activeVersion: number;
  triggerLabel: (run: ManagedPipelineRunRead) => string;
  onPick: (runId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  return (
    <li>
      <HistoryRunRow
        run={group.run}
        activeVersion={activeVersion}
        triggerLabel={triggerLabel}
        onPick={onPick}
      />
      {group.repeats.length > 0 && (
        <div className="ml-4 mt-1 border-l border-border pl-3">
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
            className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          >
            {expanded
              ? i18nT("Hide the same failure")
              : i18nT(
                  "{count, plural, one {+# more run failed the same way} other {+# more runs failed the same way}}",
                  { count: group.repeats.length },
                )}
          </button>
          {expanded && (
            <ul className="mt-1 space-y-1">
              {group.repeats.map((run) => (
                <li key={run.id}>
                  <HistoryRunRow
                    run={run}
                    activeVersion={activeVersion}
                    triggerLabel={triggerLabel}
                    onPick={onPick}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}

function HistoryRunRow({
  run,
  activeVersion,
  triggerLabel,
  onPick,
}: {
  run: ManagedPipelineRunRead;
  activeVersion: number;
  triggerLabel: (run: ManagedPipelineRunRead) => string;
  onPick: (runId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const stepChips = (run.nodes ?? []).map((node) => (
    <span
      key={node.id}
      title={i18nT("{value0} · {value1}", {
        value0: node.node_key,
        value1: node.status,
      })}
      className={cn(
        "inline-block h-3.5 w-2.5 rounded-sm",
        node.status === "succeeded" && "bg-emerald-500",
        (node.status === "failed" || node.status === "blocked") && "bg-red-500",
        node.status === "running" && "bg-amber-500",
        node.status === "pending" && "bg-muted",
        node.status === "skipped" && "bg-stone-300",
        node.status === "cancelled" && "bg-stone-400",
      )}
    />
  ));
  return (
    <button
      type="button"
      onClick={() => onPick(run.id)}
      aria-label={i18nT("Open run {value0}", { value0: run.id.slice(0, 8) })}
      className="grid w-full min-w-0 grid-cols-[auto_minmax(0,1fr)_auto_auto] items-center gap-3 rounded border bg-card px-3 py-2 text-left text-sm hover:bg-surface-hover"
    >
      <InspectorStatusPill status={run.status} />
      <div className="min-w-0">
        <div className="break-words">
          <strong>
            {run.started_at
              ? new Date(run.started_at).toLocaleString(getActiveLocale())
              : i18nT("(not started)")}
          </strong>
          <span className="text-muted-foreground">
            {" · "}
            {formatElapsed(run.started_at, run.completed_at) ?? "-"}
            {" · "}
            {triggerLabel(run)}
            {" · "}
          </span>
          <span className="text-muted-foreground">
            <RunVersionLabel run={run} activeVersion={activeVersion} />
          </span>
        </div>
        {run.content_withheld && (
          <div className="text-xs text-muted-foreground">
            {withheldRunText(run.content_withheld_reason)}
          </div>
        )}
        {/* Server-written failure text: shown as written, never through the
            translator. The run page shows the full text. */}
        {run.terminal_error_summary && (
          <div className="line-clamp-2 break-words text-xs text-red-700 dark:text-red-300">
            {safeErrorMessage(run.terminal_error_summary)}
          </div>
        )}
        <UnmappedTablesNote counts={run.aggregate_counts} />
      </div>
      <span className="hidden gap-[2px] sm:flex">{stepChips}</span>
      <span className="flex items-center gap-2">
        <span className="font-mono text-xs text-muted-foreground">
          {run.id.slice(0, 8)}
        </span>
        <IconChevronRight className="h-4 w-4 text-muted-foreground" />
      </span>
    </button>
  );
}

/** Tables and documents a run brought in that are not on the Data Map yet.
 *  The run succeeded; this says what is left to do, not that something failed. */
function UnmappedTablesNote({ counts }: { counts: Record<string, unknown> }) {
  const { t: i18nT } = useI18n();
  const count = numberCount(counts, "ontology_unmapped_tables") ?? 0;
  const documents = numberCount(counts, "ontology_unconfigured_documents") ?? 0;
  if (count <= 0 && documents <= 0) return null;
  return (
    <div className="text-xs text-muted-foreground">
      {count > 0 &&
        i18nT(
          "{count, plural, one {# table isn't on the Data Map yet.} other {# tables aren't on the Data Map yet.}}",
          { count },
        )}
      {count > 0 && documents > 0 && " "}
      {documents > 0 &&
        i18nT(
          "{count, plural, one {# document isn't set up for the Data Map yet.} other {# documents aren't set up for the Data Map yet.}}",
          { count: documents },
        )}
    </div>
  );
}
