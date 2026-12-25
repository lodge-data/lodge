import {
  IconAlertTriangle,
  IconCircleCheck,
  IconClockHour4,
  IconExternalLink,
  IconLock,
} from "@tabler/icons-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { connectionAccountHref } from "@/modules/connections/connectionLinks";

import { fieldState, type FieldState } from "./model";
import type {
  WritebackField,
  WritebackProblem,
  WritebackSource,
} from "./types";
import { useTargetsText } from "./useReviewText";

const STATE_ICON: Record<FieldState, ReactNode> = {
  writes: (
    <IconCircleCheck
      size={18}
      className="text-emerald-600 dark:text-emerald-400"
    />
  ),
  queued: (
    <IconClockHour4 size={18} className="text-sky-600 dark:text-sky-400" />
  ),
  fix: (
    <IconAlertTriangle
      size={18}
      className="text-amber-600 dark:text-amber-400"
    />
  ),
  read_only: <IconLock size={18} className="text-muted-foreground" />,
};

function useStateLabel() {
  const { t: i18nT } = useI18n();
  return (state: FieldState) =>
    ({
      writes: i18nT("Writes back"),
      queued: i18nT("Writes back once allowed"),
      fix: i18nT("Won’t write back yet"),
      read_only: i18nT("Read-only"),
    })[state];
}

export interface FieldActions {
  projectId: string;
  canConfigure: boolean;
  onFix: (source: WritebackSource, field: WritebackField) => void;
}

function FixButton({
  problem,
  field,
  source,
  actions,
}: {
  problem: WritebackProblem;
  field: WritebackField;
  source: WritebackSource;
  actions: FieldActions;
}) {
  const { t: i18nT } = useI18n();
  if (problem.fix === "allow_edits" || problem.fix === "reconnect") {
    if (!problem.account_id) return null;
    return (
      <Button asChild size="xs" variant="outline">
        <a
          href={connectionAccountHref(
            actions.projectId,
            problem.account_id,
            problem.fix === "allow_edits"
              ? (problem.action ?? undefined)
              : undefined,
          )}
          target="_blank"
          rel="noopener noreferrer"
        >
          {problem.fix === "allow_edits"
            ? i18nT("Allow edits")
            : i18nT("Reconnect")}
          <IconExternalLink aria-hidden />
        </a>
      </Button>
    );
  }
  if (!actions.canConfigure) return null;
  return (
    <Button
      size="xs"
      variant="outline"
      onClick={() => actions.onFix(source, field)}
    >
      {problem.fix === "pick_column"
        ? i18nT("Pick column")
        : i18nT("Review settings")}
    </Button>
  );
}

/** Where the field's edits land: under a tab, its columns there and any other tabs. */
function useWhereText() {
  const { t: i18nT } = useI18n();
  const targetsText = useTargetsText();
  return (field: WritebackField, place: string | undefined, muted: boolean) => {
    const here = place
      ? field.targets.filter((target) => target.place === place)
      : [];
    const elsewhere = place
      ? field.targets.filter((target) => target.place !== place)
      : field.targets;
    const lines: string[] = [];
    if (here.length) {
      const columns = [
        ...new Set(here.map((target) => target.column_label)),
      ].join(", ");
      lines.push(
        muted
          ? i18nT("Comes from column {value0}", { value0: columns })
          : i18nT("Writes to column {value0}", { value0: columns }),
      );
    }
    if (elsewhere.length) {
      const text = targetsText(elsewhere);
      lines.push(
        here.length
          ? i18nT("Also writes to: {value0}", { value0: text })
          : muted
            ? i18nT("Comes from: {value0}", { value0: text })
            : elsewhere.length > 1
              ? i18nT("Writes to the cell each value was read from: {value0}", {
                  value0: text,
                })
              : i18nT("Writes to: {value0}", { value0: text }),
      );
    }
    return lines;
  };
}

/** One field this app edits, where its edits land, and the fix when they don't. */
export function FieldRow({
  field,
  source,
  actions,
  showSource = false,
  place,
}: {
  field: WritebackField;
  source: WritebackSource;
  actions: FieldActions;
  /** In search results, name the source the row belongs to. */
  showSource?: boolean;
  /** The tab the row is listed under: its columns there, other tabs named. */
  place?: string;
}) {
  const { t: i18nT } = useI18n();
  const stateLabel = useStateLabel();
  const state = fieldState(field);
  const needsColumn = field.problems.find((p) => p.fix === "pick_column");
  const muted = state === "read_only";
  const whereText = useWhereText();
  const problems = field.problems.filter(
    (problem, index, all) =>
      all.findIndex(
        (other) => other.fix === problem.fix && other.reason === problem.reason,
      ) === index,
  );
  const needsPerson =
    !actions.canConfigure &&
    problems.some((p) => p.fix !== "allow_edits" && p.fix !== "reconnect");
  return (
    <li
      className="flex gap-2.5 px-3 py-2.5"
      data-testid="writeback-field"
      data-state={state}
    >
      <span className="mt-0.5 shrink-0" aria-hidden>
        {STATE_ICON[state]}
      </span>
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span
            className={`font-medium ${muted ? "text-muted-foreground" : ""}`}
          >
            {field.label}
          </span>
          <span className="text-xs text-muted-foreground">
            {showSource
              ? i18nT("{value0} in {value1}", {
                  value0: field.entity_label,
                  value1: source.name,
                })
              : field.entity_label}
          </span>
          <span className="ml-auto text-xs font-medium text-muted-foreground">
            {state === "queued" && needsColumn
              ? i18nT("Writes back once its column is picked")
              : stateLabel(state)}
          </span>
        </div>
        {whereText(field, place, muted).map((line) => (
          <p key={line} className="text-xs text-muted-foreground">
            {line}
          </p>
        ))}
        {muted && field.note ? (
          <p className="text-xs text-muted-foreground">
            {field.note} {i18nT("Lodge shows it read-only.")}
          </p>
        ) : null}
        {state === "queued" && needsColumn ? (
          <>
            <p className="text-xs">{needsColumn.reason}</p>
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Edits are saved in Lodge and reach this source once its column is picked.",
              )}
            </p>
          </>
        ) : state === "queued" ? (
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "Ready. Edits are saved in Lodge and reach this source once Lodge may edit it.",
            )}
          </p>
        ) : null}
        {state === "fix"
          ? problems.map((problem) => (
              <p key={problem.fix + problem.reason} className="text-xs">
                {problem.reason}
              </p>
            ))
          : null}
        {state === "fix" ? (
          <p className="text-xs text-muted-foreground">
            {i18nT("Until this is fixed, edits to this field are refused.")}
          </p>
        ) : null}
        {problems.length ? (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {problems.map((problem) => (
              <FixButton
                key={problem.fix + problem.reason}
                problem={problem}
                field={field}
                source={source}
                actions={actions}
              />
            ))}
            {needsPerson ? (
              <span className="text-xs text-muted-foreground">
                {i18nT("A project administrator can fix this.")}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  );
}
