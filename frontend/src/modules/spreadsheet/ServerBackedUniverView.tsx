import { IconRefresh } from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import {
  headerSnapshot,
  SHEET_ID,
  type TablePage,
  type TableShape,
  type UniverApiLike,
  type UniverWorkbookLike,
} from "./serverBackedWorkbook";
import type { SpreadsheetPresenceSelection } from "./useSpreadsheetPresence";
import { apiFetch } from "@/api/client";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import {
  ReadOnlyWorkbookView,
  type ApplyWorkbookCellData,
  type WorkbookCellValueMatrix,
} from "./ReadOnlyWorkbookView";
import { SpreadsheetWorkspaceSkeleton } from "./SpreadsheetWorkspaceSkeleton";
import { formatWorkbookValue } from "./readOnlyWorkbookSnapshot";
import { SPREADSHEET_DEFAULT_ROW_COUNT } from "./workbookSizing";
import { defineSourceText, getActiveLocale, useI18n } from "@/lib/i18n";

// One chunk per preview request; matches the endpoint's maximum page size.
const CHUNK_ROWS = 1000;
// Chunk fetches in flight at once.
const FETCH_CONCURRENCY = 4;
// How far beyond the visible rows to load when the viewport moves.
const VIEWPORT_PAD_ROWS = 2000;
// Beyond the background fill, viewport navigation loads rows on demand.
const BACKGROUND_PREFETCH_ROWS = 50_000;
// Include keyboard jumps and retry failed visible chunks.
const VIEWPORT_POLL_MS = 600;
// Bound each model write and drain pass so input remains responsive.
const WRITE_UNIT_CELLS = 2_500;
const FRAME_WRITE_BUDGET_MS = 8;
// Timers keep draining hidden tabs, where requestAnimationFrame would stop.
const DRAIN_INTERVAL_MS = 16;
// Backpressure bounds queued writes.
const MAX_PENDING_WRITE_UNITS = 200;
// Throttle status renders independently of model writes.
const STATUS_FLUSH_MS = 250;
interface ServerBackedUniverViewProps {
  tableId: string;
  transactionId?: string | null;
  workbookName: string;
  expectedTotalRows: number | null;
  expectedColumns: string[] | null;
  snapshotRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  jumpToSelectionRef?: MutableRefObject<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >;
  onReady?: () => void;
}

export function ServerBackedUniverView({
  tableId,
  transactionId,
  workbookName,
  expectedTotalRows,
  expectedColumns,
  snapshotRef,
  jumpToSelectionRef,
  onReady,
}: ServerBackedUniverViewProps) {
  const { t: i18nT } = useI18n();
  const versionQuery = transactionId ? `&as_of_transaction=${encodeURIComponent(transactionId)}` : "";
  const [shape, setShape] = useState<TableShape | null>(
    expectedColumns && expectedColumns.length > 0 && expectedTotalRows !== null
      ? {
          name: workbookName,
          columns: expectedColumns,
          totalRows: expectedTotalRows,
          firstPage: null,
        }
      : null,
  );
  const [loadedRows, setLoadedRows] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const snapshot = useMemo(
    () => (shape ? headerSnapshot(shape) : null),
    [shape],
  );

  // Descriptor-less workspaces (or empty descriptors) learn the table shape
  // from the first page before the workbook can mount. Shape-probe failures
  // are the only fatal errors; individual chunk failures during streaming
  // retry from later viewport visits instead of tearing the workbook down.
  useEffect(() => {
    if (shape) return;
    let cancelled = false;
    const aborter = new AbortController();
    apiFetch<TablePage>(
      `/tables/${tableId}/preview?limit=${CHUNK_ROWS}&offset=0${versionQuery}`,
      { signal: aborter.signal },
    )
      .then((page) => {
        if (cancelled) return;
        setShape({
          name: workbookName,
          columns: page.columns,
          totalRows: page.total_rows,
          firstPage: page,
        });
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setError(reason instanceof Error ? reason.message : String(reason));
        }
      });
    return () => {
      cancelled = true;
      aborter.abort();
    };
    // The workspace name is captured into the shape when it is (re)built;
    // a rename alone does not restart streaming.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape, tableId, reloadKey, versionQuery]);

  // The loader lives for the lifetime of one mounted workbook (the child is
  // keyed on tableId+reloadKey). Its cleanup is returned to
  // ReadOnlyWorkbookView so disposal stops the poll, the scroll handler,
  // and every in-flight request.
  const shapeRef = useRef(shape);
  shapeRef.current = shape;
  const navigationRef = useRef({ snapshotRef, jumpToSelectionRef, onReady });
  navigationRef.current = { snapshotRef, jumpToSelectionRef, onReady };
  const onWorkbookReady = useCallback(
    (
      univerApiRaw: unknown,
      workbookRaw: unknown,
      applyCellData: ApplyWorkbookCellData,
    ) => {
      const current = shapeRef.current;
      if (!current) return;
      const navigation = navigationRef.current;
      const workbookFacade = workbookRaw as UniverWorkbookLike;
      const univerAPI = univerApiRaw as UniverApiLike;
      if (navigation.snapshotRef)
        navigation.snapshotRef.current = () => headerSnapshot(current);
      if (navigation.jumpToSelectionRef)
        navigation.jumpToSelectionRef.current = (selection) => {
          const sheet = workbookFacade.getActiveSheet();
          if (!sheet) throw new Error("Spreadsheet is not ready");
          sheet
            .getRange(
              selection.startRow,
              selection.startColumn,
              selection.endRow - selection.startRow + 1,
              selection.endColumn - selection.startColumn + 1,
            )
            .activate();
          sheet.scrollToCell(selection.startRow, selection.startColumn, 0);
        };
      // The facade exists before its scroll controller. Announce navigation
      // readiness only after render modules have registered.
      let navigationReady = false;
      const announceReady = () => {
        if (
          !navigationReady &&
          univerAPI.getCurrentLifecycleStage() >=
            univerAPI.Enum.LifecycleStages.Rendered
        ) {
          navigationReady = true;
          navigation.onReady?.();
        }
      };
      const lifecycleSub = univerAPI.addEvent(
        univerAPI.Event.LifeCycleChanged,
        announceReady,
      );
      announceReady();
      const detachNavigation = () => {
        lifecycleSub?.dispose();
        if (navigation.snapshotRef) navigation.snapshotRef.current = null;
        if (navigation.jumpToSelectionRef)
          navigation.jumpToSelectionRef.current = null;
      };
      if (current.columns.length === 0 || current.totalRows === 0)
        return detachNavigation;
      const workbook = workbookRaw as UniverWorkbookLike;
      const { columns, totalRows } = current;
      // Rows past the engine's maximum grid row cannot be displayed (the
      // same ceiling desktop spreadsheets have).
      const displayableRows = Math.min(
        totalRows,
        SPREADSHEET_DEFAULT_ROW_COUNT - 1,
      );
      const chunkCount = Math.ceil(displayableRows / CHUNK_ROWS);
      const backgroundChunkCount = Math.min(
        chunkCount,
        Math.ceil(BACKGROUND_PREFETCH_ROWS / CHUNK_ROWS),
      );
      const chunkState = new Map<number, "queued" | "inflight" | "done">();
      const queue: number[] = [];
      const aborter = new AbortController();
      let backgroundNext = 0;
      let active = 0;
      let disposed = false;
      let reshaped = false;

      // Fetched rows are applied to the workbook model in small units on a
      // frame budget rather than in one synchronous block per chunk, so the
      // main thread stays free for scrolling and input while data streams
      // in (the approach web spreadsheets like Google Sheets take). Cell
      // matrices are built inside the budgeted drain too — building them at
      // fetch completion would itself block the frame on wide tables.
      interface WriteUnit {
        firstRowIndex: number;
        rows: Record<string, unknown>[];
      }
      const writeQueue: WriteUnit[] = [];
      let drainTimer: number | null = null;
      let writtenRowsPending = 0;
      let lastStatusFlush = 0;

      // The single live definition of "what the operator is looking at":
      // a chunk overlapping the padded visible range right now. Checked at
      // write-enqueue time so those units jump the write queue; a chunk the
      // operator has since scrolled away from gets no priority.
      const isNearViewport = (chunkIdx: number): boolean => {
        const range = workbook.getActiveSheet()?.getVisibleRange();
        if (!range) return false;
        const from = Math.max(0, range.startRow - 1 - VIEWPORT_PAD_ROWS);
        const to = range.endRow - 1 + VIEWPORT_PAD_ROWS;
        const firstRow = chunkIdx * CHUNK_ROWS;
        return firstRow + CHUNK_ROWS - 1 >= from && firstRow <= to;
      };

      const drainWrites = () => {
        drainTimer = null;
        if (disposed) return;
        const start = performance.now();
        while (
          writeQueue.length > 0 &&
          performance.now() - start < FRAME_WRITE_BUDGET_MS
        ) {
          const unit = writeQueue.shift() as WriteUnit;
          const cellValue: WorkbookCellValueMatrix = {};
          unit.rows.forEach((row, offset) => {
            const cells: WorkbookCellValueMatrix[number] = {};
            columns.forEach((column, colIdx) => {
              cells[colIdx] = { v: formatWorkbookValue(row[column]) };
            });
            cellValue[unit.firstRowIndex + offset] = cells;
          });
          applyCellData(SHEET_ID, cellValue);
          writtenRowsPending += unit.rows.length;
        }
        // Coarse counter cadence: a React commit per drain pass would spend
        // main-thread time on a label; flush at most a few times a second,
        // plus once when the queue empties so the count never sits stale.
        const now = performance.now();
        if (
          writtenRowsPending > 0 &&
          (writeQueue.length === 0 || now - lastStatusFlush >= STATUS_FLUSH_MS)
        ) {
          lastStatusFlush = now;
          const written = writtenRowsPending;
          writtenRowsPending = 0;
          setLoadedRows((count) => count + written);
        }
        if (writeQueue.length > 0) scheduleDrain();
        // Draining may have released the fetch backpressure.
        if (writeQueue.length < MAX_PENDING_WRITE_UNITS) pump();
      };

      const scheduleDrain = () => {
        if (drainTimer === null && !disposed) {
          drainTimer = window.setTimeout(drainWrites, DRAIN_INTERVAL_MS);
        }
      };

      const enqueueChunkWrites = (
        chunkIdx: number,
        rows: Record<string, unknown>[],
      ) => {
        if (disposed || rows.length === 0) return;
        const rowsPerUnit = Math.max(
          1,
          Math.floor(WRITE_UNIT_CELLS / columns.length),
        );
        const units: WriteUnit[] = [];
        for (let start = 0; start < rows.length; start += rowsPerUnit) {
          units.push({
            // +1 skips the header row.
            firstRowIndex: chunkIdx * CHUNK_ROWS + 1 + start,
            rows: rows.slice(start, start + rowsPerUnit),
          });
        }
        if (isNearViewport(chunkIdx)) {
          writeQueue.unshift(...units);
        } else {
          writeQueue.push(...units);
        }
        scheduleDrain();
      };

      const nextChunk = (): number | null => {
        // FIFO: a viewport request queues its chunks top-down, so the rows
        // the operator is looking at fill in the first fetch round.
        // Viewport chunks are never held back by write backpressure — their
        // writes jump the write queue, so what the operator sees fills in
        // even when the background fill has fetched far ahead of the drain.
        while (queue.length > 0) {
          const idx = queue.shift() as number;
          if (chunkState.get(idx) === "queued") return idx;
        }
        // Background prefetch only: pause while the write queue is deep so
        // a fast network cannot grow it without bound.
        if (writeQueue.length >= MAX_PENDING_WRITE_UNITS) return null;
        while (backgroundNext < backgroundChunkCount) {
          const idx = backgroundNext;
          backgroundNext += 1;
          if (!chunkState.has(idx)) return idx;
        }
        return null;
      };

      const pump = () => {
        while (!disposed && active < FETCH_CONCURRENCY) {
          const chunkIdx = nextChunk();
          if (chunkIdx === null) return;
          chunkState.set(chunkIdx, "inflight");
          active += 1;
          apiFetch<TablePage>(
            `/tables/${tableId}/preview?limit=${CHUNK_ROWS}&offset=${
              chunkIdx * CHUNK_ROWS
            }${versionQuery}`,
            { signal: aborter.signal },
          )
            .then((page) => {
              chunkState.set(chunkIdx, "done");
              // The descriptor the grid was sized from is a snapshot; when
              // the bound table has since grown or shrunk, remount against
              // the server's truth (once — the probe then re-reads it).
              if (page.total_rows !== totalRows && !reshaped && !disposed) {
                reshaped = true;
                setLoadedRows(0);
                setShape(null);
                return;
              }
              enqueueChunkWrites(chunkIdx, page.rows);
            })
            .catch(() => {
              // Transient chunk failure: forget it so the viewport poll
              // re-requests it while it stays visible. Never tears down the
              // already-rendered workbook.
              chunkState.delete(chunkIdx);
            })
            .finally(() => {
              active -= 1;
              if (!disposed) pump();
            });
        }
      };

      const requestRows = (startRow: number, endRow: number) => {
        const from = Math.max(0, startRow - VIEWPORT_PAD_ROWS);
        const to = Math.min(displayableRows - 1, endRow + VIEWPORT_PAD_ROWS);
        const firstChunk = Math.floor(from / CHUNK_ROWS);
        const lastChunk = Math.floor(to / CHUNK_ROWS);
        for (let idx = firstChunk; idx <= lastChunk; idx += 1) {
          if (!chunkState.has(idx)) {
            chunkState.set(idx, "queued");
            queue.push(idx);
          }
        }
        pump();
      };

      const poll = window.setInterval(() => ensureViewport(), VIEWPORT_POLL_MS);
      const ensureViewport = () => {
        if (disposed) return;
        if (
          chunkState.size >= chunkCount &&
          backgroundNext >= backgroundChunkCount
        ) {
          // Everything is loaded or in flight; the poll has nothing left
          // to discover.
          window.clearInterval(poll);
          return;
        }
        const range = workbook.getActiveSheet()?.getVisibleRange();
        if (range) {
          // Sheet rows are offset by the header row.
          requestRows(
            Math.max(0, range.startRow - 1),
            Math.max(0, range.endRow - 1),
          );
        }
      };

      // The shape probe already paid for page 0; seed it instead of
      // refetching (the queue is empty at mount, so it applies first
      // regardless of priority).
      if (current.firstPage) {
        chunkState.set(0, "done");
        enqueueChunkWrites(0, current.firstPage.rows);
      }

      const scrollSub = univerAPI.addEvent(univerAPI.Event.Scroll, () => {
        ensureViewport();
      });
      ensureViewport();
      pump();

      return () => {
        detachNavigation();
        disposed = true;
        window.clearInterval(poll);
        if (drainTimer !== null) window.clearTimeout(drainTimer);
        try {
          scrollSub?.dispose();
        } catch {
          /* already disposed */
        }
        aborter.abort();
      };
    },
    [tableId, versionQuery],
  );

  if (error) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-sm text-destructive">
        {i18nT("Failed to load table rows: {value0}", { value0: error })}
        <CompactIconButton
          label={defineSourceText("Retry loading rows")}
          tooltip={defineSourceText("Retry loading rows")}
          variant="ghost"
          size="icon-xs"
          onClick={() => {
            setError(null);
            setLoadedRows(0);
            setShape(null);
            setReloadKey((value) => value + 1);
          }}
        >
          <IconRefresh className="h-3.5 w-3.5" />
        </CompactIconButton>
      </div>
    );
  }
  if (!snapshot || !shape) {
    return (
      <div
        className="flex h-full min-w-0 flex-col"
        data-testid="server-backed-univer-loading"
      >
        <div className="min-h-0 flex-1">
          <SpreadsheetWorkspaceSkeleton includeChrome={false} />
        </div>
      </div>
    );
  }
  const complete = loadedRows >= shape.totalRows;
  return (
    <div
      className="flex h-full min-w-0 flex-col"
      data-testid="server-backed-univer"
    >
      <div className="flex h-8 shrink-0 items-center border-b px-2 text-xs text-muted-foreground">
        {complete
          ? i18nT(
              "{count, plural, one {# row · read-only view of the bound DataTable} other {# rows · read-only view of the bound DataTable}}",
              { count: shape.totalRows },
            )
          : i18nT(
              "Loaded {value0} of {value1} rows · rows load as you scroll · read-only",
              {
                value0: loadedRows.toLocaleString(getActiveLocale()),
                value1: shape.totalRows.toLocaleString(getActiveLocale()),
              },
            )}
      </div>
      <div className="min-h-0 flex-1">
        <ReadOnlyWorkbookView
          key={`${tableId}:${reloadKey}`}
          snapshot={snapshot}
          onWorkbookReady={onWorkbookReady}
          headerRow
          exactBounds
        />
      </div>
    </div>
  );
}
