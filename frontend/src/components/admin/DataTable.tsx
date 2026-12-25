import {
  IconChevronDown,
  IconChevronUp,
  IconSearch,
} from "@tabler/icons-react";
import type { ReactNode } from "react";
import { useDelayedLoading } from "@/hooks/useDelayedLoading";
import { cn, FOCUS_WITHIN_RING } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

export interface DataTableColumn<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  align?: "left" | "right" | "center";
  className?: string;
  sortable?: boolean;
}

export type DataTableSortDirection = "asc" | "desc";

interface DataTableSortState {
  key: string;
  direction: DataTableSortDirection;
}

interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  emptyState?: ReactNode;
  loading?: boolean;

  // Search bar — omitted if `search` is undefined.
  search?: {
    value: string;
    onChange: (value: string) => void;
    placeholder?: string;
  };

  // Pagination — omitted if `pagination` is undefined.
  pagination?: {
    total: number;
    offset: number;
    limit: number;
    onPageChange: (offset: number) => void;
  };

  // Optional per-row actions rendered in a right-aligned column.
  rowActions?: (row: T) => ReactNode;

  sort?: {
    value: DataTableSortState;
    onChange: (value: DataTableSortState) => void;
  };

  selection?: {
    selectedKeys: Set<string>;
    onToggleRow: (row: T) => void;
    onToggleAll: () => void;
    allSelected: boolean;
    indeterminate?: boolean;
    rowLabel?: (row: T) => string;
  };

  // Optional toolbar rendered before the table (e.g. Create button).
  toolbar?: ReactNode;
}

function alignClass(align: "left" | "right" | "center" | undefined): string {
  if (align === "right") return "text-right";
  if (align === "center") return "text-center";
  return "text-left";
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  emptyState,
  loading,
  search,
  pagination,
  rowActions,
  sort,
  selection,
  toolbar,
}: DataTableProps<T>) {
  const { t: i18nT } = useI18n();
  const showLoading = useDelayedLoading(loading ?? false);
  const hasToolbarRow = toolbar !== undefined || search !== undefined;

  return (
    <div className="flex h-full flex-col">
      {hasToolbarRow && (
        <div className="flex flex-wrap items-center gap-2 border-b border-border bg-muted/20 px-3 py-2 text-xs">
          {search && (
            <div
              className={cn(
                "flex min-w-0 flex-1 items-center gap-1 rounded border border-border bg-background px-2 py-0.5 sm:flex-initial",
                FOCUS_WITHIN_RING,
              )}
            >
              <IconSearch
                size={12}
                className="shrink-0 text-muted-foreground"
              />
              <input
                type="text"
                value={search.value}
                onChange={(e) => search.onChange(e.target.value)}
                placeholder={search.placeholder ?? i18nT("Search...")}
                className="min-w-0 flex-1 bg-transparent text-xs outline-none sm:w-56 sm:flex-initial"
              />
            </div>
          )}
          <div className="flex-1" />
          {toolbar}
        </div>
      )}

      {/* Both axes. ``overflow-y-auto`` alone clipped any table wider than its
          container with no way to reach the cut-off columns -- the Name rules
          table lost its second action button entirely and could not be
          scrolled to. Columns declare fixed widths, so "too wide" is a normal
          state, not an edge case. */}
      <div className="flex-1 overflow-auto">
        {rows.length === 0 ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {showLoading
              ? i18nT("Loading...")
              : (emptyState ?? i18nT("No results"))}
          </div>
        ) : (
          /* ``min-w-max`` keeps the declared column widths honest: without it
             ``w-full`` crushes fixed-width cells to fit and their content
             spills instead of the table scrolling. No effect when the table
             already fits. */
          <table className="w-full min-w-max text-xs">
            <thead className="sticky top-0 bg-muted/30">
              <tr>
                {selection && (
                  <th className="w-8 px-3 py-2">
                    <input
                      type="checkbox"
                      checked={selection.allSelected}
                      ref={(el) => {
                        if (el)
                          el.indeterminate = Boolean(selection.indeterminate);
                      }}
                      onChange={selection.onToggleAll}
                      aria-label={i18nT("Select all rows")}
                    />
                  </th>
                )}
                {columns.map((col) => (
                  <th
                    key={col.key}
                    className={`px-3 py-2 font-semibold text-muted-foreground ${alignClass(
                      col.align,
                    )} ${col.className ?? ""}`}
                  >
                    {col.sortable && sort ? (
                      <button
                        type="button"
                        onClick={() => {
                          const nextDirection =
                            sort.value.key === col.key &&
                            sort.value.direction === "asc"
                              ? "desc"
                              : "asc";
                          sort.onChange({
                            key: col.key,
                            direction: nextDirection,
                          });
                        }}
                        className={cn(
                          "inline-flex items-center gap-1 rounded text-xs font-semibold hover:text-foreground",
                          alignClass(col.align),
                        )}
                      >
                        <span>{col.header}</span>
                        {sort.value.key === col.key ? (
                          sort.value.direction === "asc" ? (
                            <IconChevronUp size={12} aria-hidden />
                          ) : (
                            <IconChevronDown size={12} aria-hidden />
                          )
                        ) : null}
                      </button>
                    ) : (
                      col.header
                    )}
                  </th>
                ))}
                {rowActions && <th className="w-24 px-3 py-2"></th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={rowKey(row)}
                  className="border-t border-border align-top hover:bg-surface-hover"
                >
                  {selection && (
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        checked={selection.selectedKeys.has(rowKey(row))}
                        onChange={() => selection.onToggleRow(row)}
                        aria-label={
                          selection.rowLabel
                            ? i18nT("Select {value0}", {
                                value0: selection.rowLabel(row),
                              })
                            : i18nT("Select row")
                        }
                      />
                    </td>
                  )}
                  {columns.map((col) => (
                    <td
                      key={col.key}
                      className={`px-3 py-2 ${alignClass(col.align)} ${col.className ?? ""}`}
                    >
                      {col.cell(row)}
                    </td>
                  ))}
                  {rowActions && (
                    <td className="px-3 py-2">
                      <div className="flex justify-end gap-1">
                        {rowActions(row)}
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {pagination && (
        <Pagination
          total={pagination.total}
          offset={pagination.offset}
          limit={pagination.limit}
          onPageChange={pagination.onPageChange}
        />
      )}
    </div>
  );
}

interface PaginationProps {
  total: number;
  offset: number;
  limit: number;
  onPageChange: (offset: number) => void;
}

function Pagination({ total, offset, limit, onPageChange }: PaginationProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const hasPrev = offset > 0;
  const hasNext = offset + limit < total;

  return (
    <div className="flex items-center justify-between border-t border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
      <div>
        {i18nT("Showing {value0} – {value1} {value2} of {value3}", {
          value0: total === 0 ? 0 : offset + 1,
          value1: " ",
          value2: Math.min(offset + limit, total),
          value3: total,
        })}
      </div>
      <div className="flex items-center gap-2">
        <button
          onClick={() => onPageChange(Math.max(0, offset - limit))}
          disabled={!hasPrev}
          className="rounded border border-border px-3 py-1.5 text-sm hover:bg-surface-hover disabled:opacity-40"
        >
          {i18nT("Prev")}
        </button>
        <span>
          {i18nRich("Page {value0} / {value1}", {
            value0: currentPage,
            value1: totalPages,
          })}
        </span>
        <button
          onClick={() => onPageChange(offset + limit)}
          disabled={!hasNext}
          className="rounded border border-border px-3 py-1.5 text-sm hover:bg-surface-hover disabled:opacity-40"
        >
          {i18nT("Next")}
        </button>
      </div>
    </div>
  );
}
