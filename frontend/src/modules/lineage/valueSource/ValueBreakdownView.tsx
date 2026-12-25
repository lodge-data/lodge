import { IconSearch, IconTable } from "@tabler/icons-react";
import { useMemo, useState, type KeyboardEvent } from "react";
import { useI18n } from "@/lib/i18n";
import { isEditableShortcutTarget } from "@/lib/keyboardShortcuts";
import { cn } from "@/lib/utils";
import { BreakdownGroups, BreakdownRecordList } from "./BreakdownLists";
import { amountText, filteredPhrase, howSentence, recordsPhrase, shownSumCheck } from "./breakdownText";
import { PanelError, PanelSkeleton } from "./ValueSourcePanels";
import { ValueBreakdownTable } from "./ValueBreakdownTable";
import { ValueMenuHeader } from "./ValueMenuHeader";
import type { ValueMenuRequest, ValueRef } from "./valueMenuRequest";
import {
  recordRef,
  type BreakdownSort,
  type BreakdownStep,
  type ReadBreakdown,
  type ValueBreakdown,
} from "./valueBreakdownApi";
import { useValueBreakdown, type ValueBreakdownControls } from "./useValueBreakdown";

/** The value, how it was made, and what is left out for this viewer. */
function BreakdownSummary({ request, breakdown }: { request: ValueMenuRequest; breakdown: ValueBreakdown }) {
  const i18n = useI18n();
  const { t } = i18n;
  const { contributors, measure } = breakdown;
  const check = shownSumCheck(request.how, request.value, breakdown);
  const notes: string[] = [];
  if (contributors.hidden > 0) {
    notes.push(
      t("{count, plural, one {# record you can't see is not counted here.} other {# records you can't see are not counted here.}}", {
        count: contributors.hidden,
      }),
    );
  }
  if (contributors.deleted > 0) {
    notes.push(
      t("{count, plural, one {# record no longer exists.} other {# records no longer exist.}}", {
        count: contributors.deleted,
      }),
    );
  }
  if (measure && measure.withheld > 0) {
    notes.push(
      t("{count, plural, one {# {measure} value is hidden from you and left out of these totals.} other {# {measure} values are hidden from you and left out of these totals.}}", {
        count: measure.withheld,
        measure: measure.label,
      }),
    );
  }
  return (
    <div className="space-y-1 border-b border-border px-3 py-2">
      <p className="text-xs">{howSentence(request.how, breakdown, i18n)}</p>
      {measure && !request.how?.where ? (
        <p className="text-caption text-muted-foreground">
          {check === "matches"
            ? t("{value} is the sum of {measure} over these records.", { value: request.label ?? "", measure: measure.label })
            : t("{measure} adds up to {total} over all {records}.", {
                measure: measure.label,
                total: amountText(measure.total, i18n),
                records: recordsPhrase(measure.counted, breakdown, i18n),
              })}
          {check === "differs"
            ? ` ${t("The app shows {value}, so it counted only some of these or combined them another way. The groups below show how they split.", { value: request.label ?? "" })}`
            : ""}
        </p>
      ) : null}
      {notes.map((note) => (
        <p key={note} className="text-caption text-muted-foreground">{note}</p>
      ))}
    </div>
  );
}

/** Where the drill is: every input, then each chosen group. */
function DrillPath({ path, onBackTo }: { path: readonly BreakdownStep[]; onBackTo: (depth: number) => void }) {
  const { t } = useI18n();
  if (path.length === 0) return null;
  return (
    <nav aria-label={t("Drill path")} className="flex flex-wrap items-center gap-1 border-b border-border px-3 py-1 text-caption">
      <button type="button" data-menu-item onClick={() => onBackTo(0)} className="text-primary hover:underline focus-visible:underline focus-visible:outline-none">
        {t("All")}
      </button>
      {path.map((step, index) => {
        const last = index === path.length - 1;
        return (
          <span key={`${step.dimension}:${step.key}`} className="flex min-w-0 items-center gap-1">
            <span aria-hidden className="text-muted-foreground">/</span>
            {last ? (
              <span aria-current="location" className="min-w-0 truncate font-medium">{step.label}</span>
            ) : (
              <button type="button" data-menu-item onClick={() => onBackTo(index + 1)} className="min-w-0 truncate text-primary hover:underline focus-visible:underline focus-visible:outline-none">
                {step.label}
              </button>
            )}
          </span>
        );
      })}
    </nav>
  );
}

/** Search and order for the records at this level. */
export function RecordControls({
  controls,
  breakdown,
  compact,
}: {
  controls: ValueBreakdownControls;
  breakdown: ValueBreakdown;
  compact?: boolean;
}) {
  const { t } = useI18n();
  const { measure, fields } = breakdown;
  const sorts = useMemo<{ value: BreakdownSort; label: string }[]>(
    () => [
      ...(measure ? [{ value: "impact" as const, label: t("Largest {measure}", { measure: measure.label }) }] : []),
      { value: "name", label: t("Name") },
      ...fields
        .filter((field) => field.name !== measure?.field)
        .map((field) => ({ value: `field:${field.name}` as BreakdownSort, label: field.label })),
    ],
    [measure, fields, t],
  );
  const current = sorts.some((sort) => sort.value === controls.sort) ? controls.sort : (sorts[0]?.value ?? "name");
  return (
    <div className={cn("flex items-center gap-1.5", compact ? "px-3 py-1" : "")}>
      <label className="flex min-w-0 flex-1 items-center gap-1 rounded border border-border px-1.5 py-0.5 focus-within:border-primary">
        <IconSearch size={12} aria-hidden className="shrink-0 text-muted-foreground" />
        <input
          type="search"
          value={controls.search}
          onChange={(event) => controls.setSearch(event.target.value)}
          placeholder={t("Search records")}
          aria-label={t("Search records")}
          className="min-w-0 flex-1 bg-transparent text-caption outline-none"
        />
      </label>
      <select
        aria-label={t("Order records by")}
        value={current}
        onChange={(event) => controls.orderBy(event.target.value as BreakdownSort)}
        className="max-w-[45%] rounded border border-border bg-transparent px-1 py-0.5 text-caption"
      >
        {sorts.map((sort) => (
          <option key={sort.value} value={sort.value}>{sort.label}</option>
        ))}
      </select>
    </div>
  );
}

/**
 * A derived value, broken down: how the app made it, how its inputs split
 * (status, linked record, month...), and the records at the current level,
 * each opening its own menu. Every count and amount is read as the viewer;
 * what they may not see is a count and nothing more. "Open as table" shows
 * the level as a table dialog that covers the menu: ``onTableOpenChange``
 * tells the menu to step aside while it is open.
 */
export function ValueBreakdownView({
  request,
  read,
  onSelect,
  onTableOpenChange,
  signInHref,
}: {
  request: ValueMenuRequest;
  read: ReadBreakdown;
  onSelect: (ref: ValueRef) => void;
  onTableOpenChange: (open: boolean) => void;
  signInHref?: string | null;
}) {
  const i18n = useI18n();
  const { t } = i18n;
  const controls = useValueBreakdown(request.refs, request.how, read);
  const [tablePath, setTablePath] = useState<readonly BreakdownStep[] | null>(null);
  const showTable = (next: readonly BreakdownStep[] | null) => {
    setTablePath(next);
    onTableOpenChange(next !== null);
  };
  const { state, path } = controls;
  const breakdown = state.status === "ready" ? state.data : null;
  const back = path.length ? () => controls.backTo(path.length - 1) : null;

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!back || isEditableShortcutTarget(event.target)) return;
    if (event.key === "Backspace" || (event.altKey && event.key === "ArrowLeft")) {
      event.preventDefault();
      back();
    }
  };

  return (
    <div className="flex min-h-0 flex-col" onKeyDown={onKeyDown}>
      <ValueMenuHeader title={request.label ?? t("Computed value")} subtitle={path.at(-1)?.label ?? null} onBack={back} />
      <div className={cn("min-h-0 overflow-y-auto", state.status === "ready" && state.refreshing && "opacity-60")} aria-busy={state.status !== "ready" || state.refreshing}>
        {state.status === "error" ? (
          <PanelError load={state} onRetry={controls.retry} signInHref={signInHref} />
        ) : !breakdown ? (
          <PanelSkeleton rows={4} />
        ) : breakdown.contributors.shown === 0 ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            {breakdown.contributors.hidden > 0
              ? t("{count, plural, one {This value was computed from # record you can't see.} other {This value was computed from # records you can't see.}}", { count: breakdown.contributors.hidden })
              : t("Every record this value was computed from has been deleted.")}
          </p>
        ) : (
          <>
            {path.length === 0 ? <BreakdownSummary request={request} breakdown={breakdown} /> : null}
            <DrillPath path={path} onBackTo={controls.backTo} />
            {path.length > 0 ? (
              <p className="border-b border-border px-3 py-1.5 text-caption text-muted-foreground">
                {filteredPhrase(breakdown, i18n)}
              </p>
            ) : null}
            <BreakdownGroups key={path.length} breakdown={breakdown} onDrill={controls.drill} />
            <section aria-label={t("Records")} className="py-1">
              <div className="flex items-center justify-between px-3 py-0.5">
                <span className="text-caption font-medium text-muted-foreground">
                  {t("{count, plural, one {# record} other {# records}}", { count: breakdown.records.total })}
                </span>
                <button
                  type="button"
                  data-menu-item
                  onClick={() => showTable(path)}
                  className="flex items-center gap-1 rounded px-1 text-caption text-primary hover:bg-surface-hover focus-visible:bg-accent focus-visible:outline-none"
                >
                  <IconTable size={12} aria-hidden />
                  {t("Open as table")}
                </button>
              </div>
              <RecordControls controls={controls} breakdown={breakdown} compact />
              <BreakdownRecordList
                breakdown={breakdown}
                items={state.status === "ready" ? state.items : []}
                onSelect={(record) => onSelect(recordRef(record))}
                onMore={controls.loadMore}
                loadingMore={controls.loadingMore}
              />
              {controls.moreFailure ? (
                <PanelError load={controls.moreFailure} onRetry={controls.loadMore} signInHref={signInHref} />
              ) : null}
            </section>
          </>
        )}
      </div>
      {tablePath ? (
        <ValueBreakdownTable
          request={request}
          read={read}
          path={tablePath}
          signInHref={signInHref}
          onClose={() => showTable(null)}
          onSelect={(valueRef) => {
            showTable(null);
            onSelect(valueRef);
          }}
        />
      ) : null}
    </div>
  );
}
