import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import { useState } from "react";
import type {
  ModelCatalogSyncResult,
  ModelCatalogSyncStatus,
} from "@/api/types";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { formatRelativeTime, getActiveLocale, useI18n } from "@/lib/i18n";
import { isActiveTaskStatus } from "./scheduledTaskStatus";

type Translate = ReturnType<typeof useI18n>["t"];
type ChangeKey =
  | "added"
  | "pricing_needed"
  | "retired"
  | "pinned_unlisted"
  | "relisted"
  | "updated";

/** Each change list in the report, with its heading and one-line summary. */
function changeGroups(result: ModelCatalogSyncResult, i18nT: Translate) {
  const copy: [ChangeKey, string, (count: number) => string][] = [
    ["added", i18nT("Added"), (count) => i18nT("{count} added", { count })],
    [
      "pricing_needed",
      i18nT("Pricing needed"),
      (count) =>
        i18nT("{count, plural, one {# needs pricing} other {# need pricing}}", { count }),
    ],
    [
      "retired",
      i18nT("No longer offered"),
      (count) => i18nT("{count} no longer offered", { count }),
    ],
    [
      "pinned_unlisted",
      i18nT("No longer offered, kept for a pinned workload"),
      (count) =>
        i18nT(
          "{count, plural, one {# kept for a pinned workload} other {# kept for pinned workloads}}",
          { count },
        ),
    ],
    [
      "relisted",
      i18nT("Offered again"),
      (count) => i18nT("{count} offered again", { count }),
    ],
    ["updated", i18nT("Updated"), (count) => i18nT("{count} updated", { count })],
  ];
  return copy
    .map(([key, heading, summary]) => ({
      key,
      heading,
      summary: summary(result[key].length),
      refs: result[key],
    }))
    .filter((group) => group.refs.length > 0);
}

export function ModelCatalogSyncLine({
  status,
}: {
  status: ModelCatalogSyncStatus | null;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  if (!status) return null;

  const recorded = status.last_result;
  const result = recorded && "added" in recorded ? recorded : null;
  const runError = recorded && "error" in recorded ? recorded.error : null;
  const problems = runError
    ? [i18nT("The sync could not run: {error}", { error: runError })]
    : (result?.problems ?? []);
  const groups = result ? changeGroups(result, i18nT) : [];
  const active = isActiveTaskStatus(status.task.last_status);
  const lastAt = recorded ? status.last_result_at : status.task.last_run_at;

  return (
    <div className="border-b border-border px-3 py-1.5 text-xs">
      <div className="flex min-w-0 items-center gap-2">
        {groups.length + problems.length > 0 && (
          <CompactIconButton
            label={
              open
                ? i18nT("Hide catalog changes")
                : i18nT("Show catalog changes")
            }
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
          >
            {open ? (
              <IconChevronDown size={12} />
            ) : (
              <IconChevronRight size={12} />
            )}
          </CompactIconButton>
        )}
        <span className="truncate text-muted-foreground">
          {active
            ? status.task.progress_message || i18nT("Catalog sync is running")
            : lastAt
              ? i18nT("Catalog synced {when}", {
                  when: formatRelativeTime(lastAt, getActiveLocale()),
                })
              : i18nT("Catalog has not synced yet")}
          {!active &&
            groups.map((group) => (
              <span key={group.key}>
                {" · "}
                {group.summary}
              </span>
            ))}
        </span>
        {!active && problems.length > 0 && (
          <span className="ml-auto shrink-0 rounded bg-destructive/10 px-1.5 py-0.5 text-[10px] text-destructive">
            {i18nT("{count, plural, one {# source failed} other {# sources failed}}", { count: problems.length })}
          </span>
        )}
      </div>
      {open && (
        <div className="mt-1.5 max-h-48 space-y-1.5 overflow-y-auto pl-5">
          {problems.map((problem) => (
            <div key={problem} className="text-destructive">
              {problem}
            </div>
          ))}
          {groups.map((group) => (
            <div key={group.key}>
              <div className="text-muted-foreground">{group.heading}</div>
              <div className="font-mono text-foreground">
                {group.refs.join(", ")}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
