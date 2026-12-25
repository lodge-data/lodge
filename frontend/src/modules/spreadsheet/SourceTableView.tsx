import { IconArrowDown, IconArrowUp, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { useI18n } from "@/lib/i18n";
import {
  fetchRowOrigin,
  type RowOrigin,
} from "@/modules/lineage/valueSource/rowOriginApi";
import { ServerBackedUniverView } from "./ServerBackedUniverView";
import type { SpreadsheetPresenceSelection } from "./useSpreadsheetPresence";
import { cellRef } from "./a1Notation";

function sourceColumnNames(locator: Record<string, unknown>): string[] {
  const cell = locator.cell as { column?: unknown } | undefined;
  return [
    ...new Set(
      [
        locator.column,
        cell?.column,
        ...(Array.isArray(locator.columns) ? locator.columns : []),
      ].filter(
        (value): value is string =>
          typeof value === "string" && value.length > 0,
      ),
    ),
  ];
}

/** A cited version is a read-only view. Opening it never changes a saved workbook or checkout. */
export function SourceTableView({
  tableId,
  locator,
}: {
  tableId: string;
  locator: Record<string, unknown>;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  const [origin, setOrigin] = useState<RowOrigin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [index, setIndex] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const jumpRef = useRef<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >(null);
  const snapshotRef = useRef<(() => Record<string, unknown>) | null>(null);
  const navigatorRef = useRef<HTMLDivElement | null>(null);
  const cell = locator.cell as { row_key?: string } | undefined;
  const rowKey =
    typeof locator.row_key === "string"
      ? locator.row_key
      : (cell?.row_key ?? "");
  const transactionId =
    typeof locator.transaction_id === "string" ? locator.transaction_id : null;
  const columns = useMemo(() => sourceColumnNames(locator), [locator]);
  useEffect(() => {
    const abort = new AbortController();
    setOrigin(null);
    setError(null);
    setReady(false);
    setIndex(0);
    setDismissed(false);
    fetchRowOrigin({ tableId, rowKey, transactionId }, 0, abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setOrigin(value);
      },
      (reason: unknown) => {
        if (!abort.signal.aborted)
          setError(reason instanceof Error ? reason.message : String(reason));
      },
    );
    return () => abort.abort();
  }, [tableId, rowKey, transactionId]);
  const targets = useMemo(() => {
    const cells = origin?.row?.cells ?? [];
    return columns.length
      ? columns.filter((name) => cells.some((item) => item.column === name))
      : [];
  }, [columns, origin]);
  const unavailable = columns.length - targets.length;
  const go = useCallback(
    (next: number) => {
      if (targets.length) setIndex((next + targets.length) % targets.length);
    },
    [targets.length],
  );
  useEffect(() => {
    if (
      !ready ||
      dismissed ||
      !origin?.row ||
      (columns.length > 0 && targets.length === 0)
    )
      return;
    const snapshot = snapshotRef.current?.();
    const sheets = snapshot?.sheets as
      | Record<
          string,
          { cellData?: Record<string, Record<string, { v?: unknown }>> }
        >
      | undefined;
    const [sheetId, sheet] = Object.entries(sheets ?? {})[0] ?? [];
    if (!sheetId) return;
    const header = sheet.cellData?.["0"] ?? {};
    const column = Object.keys(header).find(
      (key) => header[key].v === targets[index],
    );
    if (targets.length && column === undefined) return;
    jumpRef.current?.({
      sheetId,
      startRow: origin.row.number,
      endRow: origin.row.number,
      startColumn: column === undefined ? 0 : Number(column),
      endColumn:
        column === undefined
          ? Math.max(0, Object.keys(header).length - 1)
          : Number(column),
    });
  }, [ready, dismissed, origin, targets, index, columns.length]);
  const onReady = useCallback(() => {
    setReady(true);
    navigatorRef.current?.focus({ preventScroll: true });
  }, []);
  if (error)
    return (
      <p role="alert" className="p-3 text-sm text-destructive">
        {error}
      </p>
    );
  if (!origin)
    return (
      <p role="status" className="p-3 text-sm">
        {i18nT("Locating source cells…")}
      </p>
    );
  if (!origin.found || !origin.row)
    return (
      <p role="status" className="p-3 text-sm">
        {i18nT("The cited row is not available in this version.")}
      </p>
    );
  return (
    <div
      className="flex h-full min-h-0 min-w-0 flex-col"
      data-testid="source-table-view"
      onKeyDownCapture={(event) => {
        if (dismissed) return;
        if (
          event.key === "Enter" &&
          !(
            event.target instanceof HTMLElement &&
            event.target.closest("button, a, input, textarea, select")
          )
        ) {
          event.preventDefault();
          go(index + (event.shiftKey ? -1 : 1));
        }
        if (event.key === "Escape") setDismissed(true);
      }}
    >
      {!dismissed ? (
        <div
          ref={navigatorRef}
          tabIndex={0}
          className="flex h-9 shrink-0 items-center gap-2 border-b px-2 text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          role="toolbar"
          aria-label={i18nT("Source cells")}
        >
          <span className="min-w-0 truncate font-medium">
            {origin.table.name}
          </span>
          <span
            className="min-w-0 truncate text-muted-foreground"
            role="status"
          >
            {targets.length
              ? i18nT(
                  "Source cell {value0} of {value1} · {value2} · {value3}",
                  {
                    value0: index + 1,
                    value1: targets.length,
                    value2: cellRef(
                      origin.row.number,
                      origin.row.cells.findIndex(
                        (cell) => cell.column === targets[index],
                      ),
                    ),
                    value3: targets[index],
                  },
                )
              : columns.length
                ? i18nT("The cited columns are unavailable.")
                : i18nT("Source row {value0} · columns not recorded", {
                    value0: origin.row.number,
                  })}
          </span>
          {unavailable > 0 ? (
            <span className="text-muted-foreground">
              {i18nT("{value0} unavailable", { value0: unavailable })}
            </span>
          ) : null}
          {origin.committed_at ? (
            <time
              className="ml-auto hidden whitespace-nowrap text-muted-foreground sm:block"
              dateTime={origin.committed_at}
            >
              {formatDateTime(origin.committed_at, {
                month: "short",
                day: "numeric",
                year: "numeric",
                hour: "numeric",
                minute: "2-digit",
                timeZoneName: "short",
              })}
            </time>
          ) : null}
          <CompactIconButton
            label={i18nT("Previous source cell")}
            disabled={targets.length < 2}
            onClick={() => go(index - 1)}
          >
            <IconArrowUp size={14} />
          </CompactIconButton>
          <CompactIconButton
            label={i18nT("Next source cell")}
            disabled={targets.length < 2}
            onClick={() => go(index + 1)}
          >
            <IconArrowDown size={14} />
          </CompactIconButton>
          <CompactIconButton
            label={i18nT("Dismiss source navigation")}
            onClick={() => setDismissed(true)}
          >
            <IconX size={14} />
          </CompactIconButton>
        </div>
      ) : null}
      <div className="min-h-0 flex-1">
        <ServerBackedUniverView
          key={`${tableId}:${origin.transaction_id ?? "live"}`}
          tableId={tableId}
          transactionId={origin.transaction_id}
          workbookName={origin.table.name}
          expectedTotalRows={null}
          expectedColumns={null}
          snapshotRef={snapshotRef}
          jumpToSelectionRef={jumpRef}
          onReady={onReady}
        />
      </div>
    </div>
  );
}
