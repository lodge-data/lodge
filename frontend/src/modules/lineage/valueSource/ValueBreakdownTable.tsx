import { IconArrowDown, IconArrowUp } from "@tabler/icons-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useMemo } from "react";
import { useI18n } from "@/lib/i18n";
import { fieldValueText, filteredPhrase, howSentence } from "./breakdownText";
import { ListButton } from "./ListButton";
import { PanelError, PanelSkeleton } from "./ValueSourcePanels";
import { RecordControls } from "./ValueBreakdownView";
import type { ValueMenuRequest, ValueRef } from "./valueMenuRequest";
import {
  recordRef,
  type BreakdownField,
  type BreakdownSort,
  type BreakdownStep,
  type ReadBreakdown,
} from "./valueBreakdownApi";
import { useValueBreakdown } from "./useValueBreakdown";

/** Rows per read in the table. */
const TABLE_PAGE = 100;

function SortHeader({
  label,
  sort,
  current,
  order,
  numeric,
  onSort,
}: {
  label: string;
  sort: BreakdownSort;
  current: BreakdownSort;
  order: "asc" | "desc";
  numeric?: boolean;
  onSort: (sort: BreakdownSort, order: "asc" | "desc") => void;
}) {
  const active = sort === current;
  const next = active ? (order === "asc" ? "desc" : "asc") : numeric ? "desc" : "asc";
  const Arrow = order === "asc" ? IconArrowUp : IconArrowDown;
  return (
    <th
      scope="col"
      aria-sort={active ? (order === "asc" ? "ascending" : "descending") : "none"}
      className={`sticky top-0 bg-popover px-3 py-1.5 font-medium ${numeric ? "text-right" : "text-left"}`}
    >
      <button type="button" onClick={() => onSort(sort, next)} className="inline-flex items-center gap-1 hover:text-foreground focus-visible:underline focus-visible:outline-none">
        {label}
        {active ? <Arrow size={11} aria-hidden /> : null}
      </button>
    </th>
  );
}

/**
 * A derived value's records at one drill level as a table: every column the
 * app read and every grouping, ordered and searched on the server, a page at
 * a time. A row opens that record's own value menu.
 */
export function ValueBreakdownTable({
  request,
  read,
  path,
  onSelect,
  onClose,
  signInHref,
}: {
  request: ValueMenuRequest;
  read: ReadBreakdown;
  path: readonly BreakdownStep[];
  onSelect: (ref: ValueRef) => void;
  onClose: () => void;
  signInHref?: string | null;
}) {
  const i18n = useI18n();
  const { t } = i18n;
  const controls = useValueBreakdown(request.refs, request.how, read, { pageSize: TABLE_PAGE, initialPath: path });
  const { state } = controls;
  const breakdown = state.status === "ready" ? state.data : null;
  const items = state.status === "ready" ? state.items : [];
  const fields = breakdown?.fields;
  const measureName = breakdown?.measure?.field ?? null;
  // The measure leads, ordered by impact; the other columns order by themselves.
  const columns = useMemo<BreakdownField[]>(
    () =>
      fields
        ? [
            ...fields.filter((field) => field.name === measureName),
            ...fields.filter((field) => field.name !== measureName),
          ]
        : [],
    [fields, measureName],
  );
  const sortOf = (field: BreakdownField): BreakdownSort => (field.name === measureName ? "impact" : `field:${field.name}`);
  const title = request.label ?? t("Computed value");
  const where = path.map((step) => step.label).join(" / ");

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        className="flex h-[min(88dvh,860px)] w-[min(96vw,1100px)] max-w-[96vw] flex-col gap-0 overflow-hidden p-0 sm:max-w-[min(96vw,1100px)]"
        data-testid="value-breakdown-table"
        onKeyDown={(event) => event.stopPropagation()}
      >
        <DialogHeader className="shrink-0 space-y-1 border-b border-border px-5 py-4 pr-12">
          <DialogTitle className="break-words text-base">
            {where ? t("{value} · {group}", { value: title, group: where }) : title}
          </DialogTitle>
          <DialogDescription>
            {breakdown ? howSentence(request.how, breakdown, i18n) : t("Loading...")}
          </DialogDescription>
          {breakdown ? (
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <span className="text-caption text-muted-foreground">{filteredPhrase(breakdown, i18n)}</span>
              <div className="min-w-[240px] flex-1">
                <RecordControls controls={controls} breakdown={breakdown} />
              </div>
            </div>
          ) : null}
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-auto" aria-busy={state.status !== "ready" || state.refreshing}>
          {state.status === "error" ? (
            <PanelError load={state} onRetry={controls.retry} signInHref={signInHref} />
          ) : !breakdown ? (
            <PanelSkeleton rows={8} />
          ) : items.length === 0 ? (
            <p className="px-5 py-4 text-xs text-muted-foreground">{t("No records match.")}</p>
          ) : (
            <table className={`w-full border-collapse text-xs ${state.status === "ready" && state.refreshing ? "opacity-60" : ""}`}>
              <thead className="text-caption text-muted-foreground">
                <tr className="border-b border-border">
                  <SortHeader label={t("Name")} sort="name" current={controls.sort} order={controls.order} onSort={controls.orderBy} />
                  {breakdown.types.length > 1 ? (
                    <th scope="col" className="sticky top-0 bg-popover px-3 py-1.5 text-left font-medium">{t("Type")}</th>
                  ) : null}
                  {columns.map((field) => (
                    <SortHeader
                      key={field.name}
                      label={field.label}
                      sort={sortOf(field)}
                      current={controls.sort}
                      order={controls.order}
                      numeric={field.value_type === "number"}
                      onSort={controls.orderBy}
                    />
                  ))}
                </tr>
              </thead>
              <tbody>
                {items.map((record) => (
                  <tr key={record.id} className="border-b border-border/60 hover:bg-surface-hover">
                    <td className="px-3 py-1">
                      <button
                        type="button"
                        onClick={() => onSelect(recordRef(record))}
                        className="text-left font-medium text-primary hover:underline focus-visible:underline focus-visible:outline-none"
                      >
                        {record.name ?? record.type_label}
                      </button>
                    </td>
                    {breakdown.types.length > 1 ? <td className="px-3 py-1 text-muted-foreground">{record.type_label}</td> : null}
                    {columns.map((field) => (
                      <td key={field.name} className={`px-3 py-1 ${field.value_type === "number" ? "text-right tabular-nums" : ""}`}>
                        {fieldValueText(record.values[field.name], field, i18n)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {breakdown?.records.has_more ? (
            <ListButton onClick={controls.loadMore} disabled={controls.loadingMore}>
              {controls.loadingMore
                ? t("Loading...")
                : t("Show {value0} more", { value0: Math.min(TABLE_PAGE, breakdown.records.total - items.length) })}
            </ListButton>
          ) : null}
          {controls.moreFailure ? (
            <PanelError load={controls.moreFailure} onRetry={controls.loadMore} signInHref={signInHref} />
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
