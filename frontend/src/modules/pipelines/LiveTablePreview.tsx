import { usePolledGet } from "@/hooks/usePolledGet";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";

/** Rows shown in the live view; the table itself keeps every row. */
const LIVE_TAIL_ROWS = 50;
const LIVE_REFRESH_MS = 5000;

interface RecentRows {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  total_rows: number | null;
  /** False when the table's history cannot show arrival order. */
  arrival_order: boolean;
}

function cellText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** The newest rows of a table that keeps getting rows, refreshed while open.
 *  Newest first; the full table opens from the output link. */
export function LiveTablePreview({ datatableId }: { datatableId: string }) {
  const { t: i18nT, formatNumber } = useI18n();
  const { data: page, error } = usePolledGet<RecentRows>(
    `/tables/${encodeURIComponent(datatableId)}/recent-rows?limit=${LIVE_TAIL_ROWS}`,
    LIVE_REFRESH_MS,
  );

  if (!page) {
    return error ? (
      <p role="alert" className="text-sm text-destructive">
        {error}
      </p>
    ) : (
      <div
        role="status"
        aria-label={i18nT("Loading newest rows")}
        className="space-y-1.5"
      >
        {[0, 1, 2, 3, 4].map((row) => (
          <Skeleton key={row} className="h-6 w-full" />
        ))}
      </div>
    );
  }
  const counts = { shown: formatNumber(page.rows.length) };
  return (
    <div className="space-y-2" data-testid="live-table-preview">
      <p className="text-xs text-muted-foreground">
        {page.total_rows !== null && (
          <>
            {i18nT("{total} rows.", {
              total: formatNumber(page.total_rows),
            })}{" "}
          </>
        )}
        {page.arrival_order
          ? i18nT(
              "Showing the newest {shown}, newest first. Refreshes every 5 seconds.",
              counts,
            )
          : i18nT(
              "Showing {shown} in stored order. Refreshes every 5 seconds.",
              counts,
            )}
      </p>
      <div className="max-h-[60vh] overflow-auto rounded border border-border">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-muted">
            <tr>
              {page.columns.map((column) => (
                <th
                  key={column}
                  className="whitespace-nowrap px-2 py-1 text-left font-medium"
                >
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {page.rows.map((row, index) => (
              <tr key={index} className="border-t border-border/60">
                {page.columns.map((column) => (
                  <td
                    key={column}
                    className="whitespace-nowrap px-2 py-1 font-mono tabular-nums"
                  >
                    {cellText(row[column])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {error ? (
        <p className="text-xs text-destructive">
          {i18nT("Refresh failed: {error}", { error })}
        </p>
      ) : null}
    </div>
  );
}
