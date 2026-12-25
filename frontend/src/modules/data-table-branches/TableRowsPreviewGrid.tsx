import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { formatNumber, useI18n } from "@/lib/i18n";
import type { TableRowsPreviewPage } from "./useTableRowsPreview";
/** Fixed width of every preview column. One value for header and body is
 * what keeps a value under its own header: the table uses a fixed layout, so
 * column widths come from the shared `<colgroup>`, never from a row's
 * content. */
export const TABLE_ROWS_PREVIEW_COLUMN_WIDTH_REM = 12;

/** A page of table rows as one real `<table>`: the header and every body row
 * share a single column grid (`table-layout: fixed` + one `<colgroup>`), each
 * cell truncates with an ellipsis and carries its full value as a `title`, and
 * a table wider than its card scrolls horizontally inside the card instead of
 * clipping the rightmost columns. */
export function TableRowsPreviewTable({
  columns,
  rows,
}: {
  columns: string[];
  rows: { key: string; values: string[] }[];
}) {
  const minWidth = `${Math.max(columns.length, 1) * TABLE_ROWS_PREVIEW_COLUMN_WIDTH_REM}rem`;
  return (
    <div
      className="w-full min-w-0 max-w-full overflow-x-auto rounded-sm border border-border bg-background"
      data-testid="table-rows-preview-scroll"
    >
      <table
        className="w-full border-collapse font-mono text-label leading-5"
        style={{ tableLayout: "fixed", minWidth }}
      >
        <colgroup>
          {columns.map((column) => (
            <col
              key={column}
              style={{ width: `${TABLE_ROWS_PREVIEW_COLUMN_WIDTH_REM}rem` }}
            />
          ))}
        </colgroup>
        <thead className="bg-muted/40">
          <tr className="border-b border-border">
            {columns.map((column) => (
              <th
                key={column}
                scope="col"
                title={column}
                className="truncate border-r border-border px-2 py-1.5 text-left text-caption font-semibold uppercase text-muted-foreground last:border-r-0"
              >
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.key}
              className="border-b border-border last:border-b-0"
            >
              {columns.map((column, index) => {
                const value = row.values[index] ?? "";
                return (
                  <td
                    key={column}
                    title={value || undefined}
                    className="truncate border-r border-border px-2 py-1.5 last:border-r-0"
                  >
                    {value}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** "{start}-{end} of {total}" plus previous/next controls for one page of
 * `useTableRowsPreview`. Shared by every caller so the offset math and
 * button wiring live in exactly one place. */
export function TableRowsPreviewPager({
  offset,
  pageSize,
  page,
  onOffsetChange,
}: {
  offset: number;
  /** The page size passed to `useTableRowsPreview`. Paging math uses this,
   * not `page.rows.length`, because the last page can be shorter than a
   * full page -- stepping back from it must land on the previous FULL
   * page's start, not `offset - page.rows.length`. */
  pageSize: number;
  page: TableRowsPreviewPage;
  onOffsetChange: (next: number) => void;
}) {
  const { t: i18nT, locale } = useI18n();
  return (
    <div className="flex items-center justify-end gap-2 text-xs text-muted-foreground">
      <span>
        {i18nT("{start}-{end} of {total}", {
          start: formatNumber(page.total_rows === 0 ? 0 : offset + 1, locale),
          end: formatNumber(offset + page.rows.length, locale),
          total: formatNumber(page.total_rows, locale),
        })}
      </span>
      <Button
        type="button"
        variant="outline"
        size="icon-xs"
        aria-label={i18nT("Previous rows")}
        disabled={offset === 0}
        onClick={() => onOffsetChange(Math.max(0, offset - pageSize))}
      >
        <IconChevronLeft className="h-3.5 w-3.5" />
      </Button>
      <Button
        type="button"
        variant="outline"
        size="icon-xs"
        aria-label={i18nT("Next rows")}
        disabled={!page.has_more}
        onClick={() => onOffsetChange(offset + pageSize)}
      >
        <IconChevronRight className="h-3.5 w-3.5" />
      </Button>
    </div>
  );
}
