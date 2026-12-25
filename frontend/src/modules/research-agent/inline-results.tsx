/**
 * Shared inline result renderers for the research conversation stream.
 *
 * Both components are used exclusively by `ResearchView`'s
 * `ToolResultBlock`. Workspace-specific results no longer render
 * cell output -- workspace runtimes own their richer native output
 * iframe -- so the Python-envelope renderer from the old
 * `modules/data-analysis/cell-output.tsx` is gone.
 */

import { useEffect, useRef, useState } from "react";
import { useI18n, getActiveLocale } from "@/lib/i18n";

type TableColumn = string | { name: string; type?: string };

/**
 * Rows rendered inline before the table stops adding DOM nodes. Matches
 * `MAX_PREVIEW_ITEMS` in `backend/core/agent/loop/ui_payload.py`, so a
 * freshly-bounded payload is never cut twice; the cap earns its keep on
 * conversations persisted before that bound existed.
 */
const INLINE_TABLE_RENDER_LIMIT = 200;

function tableColumnName(column: TableColumn): string {
  return typeof column === "string" ? column : column.name;
}

// Some tool payloads emit `render_hint: "table"` with rows but no
// columns (e.g. legacy `query_spreadsheet_workspace.list` results).
// Falling back to the union of row keys keeps those rows visible
// instead of crashing the whole conversation render.
function deriveColumnsFromRows(rows: Record<string, unknown>[]): TableColumn[] {
  const seen = new Set<string>();
  const ordered: string[] = [];
  for (const row of rows) {
    for (const key of Object.keys(row)) {
      if (!seen.has(key)) {
        seen.add(key);
        ordered.push(key);
      }
    }
  }
  return ordered;
}

function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) return "--";
  if (typeof value === "number") {
    return Number.isInteger(value)
      ? value.toLocaleString(getActiveLocale())
      : value.toLocaleString(getActiveLocale(), { maximumFractionDigits: 2 });
  }
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

/**
 * Inline data table rendered inline inside the conversation stream.
 * Callers may pass `onExpand` to hand off to a fuller workspace view.
 */
export function InlineTableResult({
  tool,
  columns,
  rows,
  rowCount,
  truncated,
  onExpand,
}: {
  tool: string;
  // Optional because tool-result payloads are unvalidated JSON; a
  // malformed result with `render_hint: "table"` but no columns/rows/
  // row_count should render gracefully, not crash the whole conversation.
  columns?: TableColumn[];
  rows?: Record<string, unknown>[];
  rowCount?: number;
  truncated: boolean;
  onExpand?: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [showRaw, setShowRaw] = useState(false);
  const safeRows = rows ?? [];
  const safeColumns = columns ?? deriveColumnsFromRows(safeRows);
  const columnNames = safeColumns.map(tableColumnName);
  const effectiveRowCount = rowCount ?? safeRows.length;
  // The backend bounds tool-result payloads before they stream, but
  // conversations persisted before that bound existed still carry the
  // full row set in their metadata. This table renders one <tr> per row
  // with no virtualization, so an unbounded replay is what took the tab
  // down. Cap here too and say so, rather than trusting the payload.
  const visibleRows = safeRows.slice(0, INLINE_TABLE_RENDER_LIMIT);
  const withheldRows = safeRows.length - visibleRows.length;

  return (
    <div className="rounded-md border bg-muted/30 text-xs">
      <div className="flex items-center justify-between px-3 py-1.5">
        <span className="text-green-600 dark:text-green-400">
          {i18nRich("{tool} -- {rowCount, plural, one {# row} other {# rows}}{truncated}{visibleSummary}", {
            tool,
            rowCount: effectiveRowCount,
            truncated: truncated ? i18nT(" (truncated)") : "",
            visibleSummary:
              withheldRows > 0
                ? i18nT(" -- showing first {count}", {
                    count: visibleRows.length.toLocaleString(getActiveLocale()),
                  })
                : "",
          })}
        </span>
        <div className="flex items-center gap-2">
          {onExpand && (
            <button
              onClick={onExpand}
              className="text-caption text-muted-foreground hover:text-foreground"
            >
              {i18nT("Expand")}
            </button>
          )}
          <button
            onClick={() => setShowRaw(!showRaw)}
            className="text-caption text-muted-foreground hover:text-foreground"
          >
            {showRaw ? i18nT("Table") : i18nT("JSON")}
          </button>
        </div>
      </div>

      {showRaw ? (
        <pre className="max-h-48 overflow-auto border-t px-3 py-1 text-caption text-muted-foreground">
          {JSON.stringify({ columns: safeColumns, rows: visibleRows }, null, 2)}
        </pre>
      ) : safeRows.length === 0 ? (
        <div className="border-t px-3 py-2 text-muted-foreground">
          {i18nT("No rows returned.")}
        </div>
      ) : (
        <div className="max-h-80 overflow-auto border-t">
          <table className="w-full text-left">
            {/* Opaque header: a translucent sticky header lets scrolled row
                text bleed through and overlap the column labels. */}
            <thead className="sticky top-0 bg-muted">
              <tr>
                {columnNames.map((col) => (
                  <th
                    key={col}
                    className="whitespace-nowrap border-b px-3 py-1.5 font-medium text-foreground"
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row, i) => (
                <tr
                  key={i}
                  className="border-b border-border/50 hover:bg-surface-hover"
                >
                  {columnNames.map((col) => (
                    <td
                      key={col}
                      className="whitespace-nowrap px-3 py-1 text-muted-foreground"
                    >
                      {formatCellValue(row[col])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/**
 * Inline Vega-Lite chart. Lazy-imports vega-embed so the chat bundle
 * doesn't pay the viz cost until a figure actually renders.
 */
export function InlineChartResult({
  tool,
  spec,
}: {
  tool: string;
  spec: Record<string, unknown>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const containerRef = useRef<HTMLDivElement>(null);
  const [showRaw, setShowRaw] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!containerRef.current || showRaw) return;
    let cancelled = false;

    import("vega-embed").then(({ default: embed }) => {
      if (cancelled || !containerRef.current) return;
      embed(containerRef.current, spec as never, {
        actions: false,
        theme: "dark",
        renderer: "canvas",
      }).catch((err: Error) => {
        if (!cancelled) setError(err.message);
      });
    });

    return () => {
      cancelled = true;
    };
  }, [spec, showRaw]);

  return (
    <div className="rounded-md border bg-muted/30 text-xs">
      <div className="flex items-center justify-between px-3 py-1.5">
        <span className="text-green-600 dark:text-green-400">
          {i18nRich("{value0} -- chart", { value0: tool })}
        </span>
        <button
          onClick={() => setShowRaw(!showRaw)}
          className="text-caption text-muted-foreground hover:text-foreground"
        >
          {showRaw ? i18nT("Chart") : i18nT("JSON")}
        </button>
      </div>
      {error && (
        <div className="border-t px-3 py-2 text-destructive">
          {i18nRich("Failed to render chart: {value0}", { value0: error })}
        </div>
      )}
      {showRaw ? (
        <pre className="max-h-48 overflow-auto border-t px-3 py-1 text-caption text-muted-foreground">
          {JSON.stringify(spec, null, 2)}
        </pre>
      ) : (
        <div
          ref={containerRef}
          className="border-t p-2"
          style={{ minHeight: 200 }}
        />
      )}
    </div>
  );
}
