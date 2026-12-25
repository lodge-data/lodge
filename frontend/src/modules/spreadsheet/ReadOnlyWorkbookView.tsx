import { IconLoader2 } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";

import { CellInspector } from "./CellInspector";
import { readCell, type InspectedCell } from "./inspectedCell";
import { normalizeSpreadsheetWorkbookBounds } from "./workbookSizing";
import { useI18n } from "@/lib/i18n";
import { loadUniverLocale } from "./univerLocale";

/** One sheet's worth of streamed cell values, keyed row index -> column index. */
export type WorkbookCellValueMatrix = Record<
  number,
  Record<number, { v: string | number | boolean }>
>;

/**
 * Writes a batch of cell values straight into the mounted workbook's model.
 *
 * This executes Univer's ``SetRangeValuesMutation`` directly instead of the
 * ``FRange.setValues`` command: the command path synchronously reads every
 * overwritten cell to build an undo diff, runs the sheet-interceptor chain
 * (including auto-height text measurement), and checks edit permissions —
 * all main-thread work a streaming bulk load does not need. The raw mutation
 * only writes the cell matrix and marks the affected range dirty for the
 * renderer (the same path collaborative remote edits take), and it applies
 * while the workbook stays engine-locked read-only, so streaming never has
 * to unlock the workbook at all.
 */
export type ApplyWorkbookCellData = (
  subUnitId: string,
  cellValue: WorkbookCellValueMatrix,
) => void;

/**
 * Standalone read-only Univer workbook renderer — full xlsx styling without the
 * collaborative workspace machinery. `UniverMount` boots only against a live
 * Yjs document; this mounts Univer directly from a snapshot (e.g. the one
 * `import_source_workbook` produces server-side) with all chrome disabled, for
 * previewing a delivered spreadsheet file in place. Mirrors UniverMount's boot
 * (createUniver + createWorkbook), minus realtime/presence/autosave.
 */
export function ReadOnlyWorkbookView({
  snapshot,
  onWorkbookReady,
  exactBounds = false,
  headerRow = false,
}: {
  snapshot: Record<string, unknown>;
  /** Row 1 holds column names, so the cell inspector can name a cell's column. */
  headerRow?: boolean;
  /**
   * Keep the snapshot's own rowCount/columnCount instead of normalizing to
   * the full default grid. Used by streamed server-backed workbooks, where
   * the sheet must end exactly at the table's last row so end-of-sheet
   * navigation (Ctrl/Cmd+End, Ctrl/Cmd+Down) lands on real data.
   */
  exactBounds?: boolean;
  /**
   * Called once the workbook has mounted and been locked read-only, with
   * the Univer facade objects (`univerAPI`, `workbook`) and a direct
   * model-write function (`applyCellData`). Lets a caller stream
   * additional cell data into the mounted workbook (see
   * `ServerBackedUniverView`). May return a cleanup function, invoked
   * before the workbook is disposed. The facade objects are typed
   * `unknown` because this module deliberately avoids compile-time
   * coupling to the lazily imported Univer SDK types.
   */
  onWorkbookReady?: (
    univerAPI: unknown,
    workbook: unknown,
    applyCellData: ApplyWorkbookCellData,
  ) => void | (() => void);
}) {
  const { locale, t: i18nT } = useI18n();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [booting, setBooting] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [inspected, setInspected] = useState<InspectedCell | null>(null);
  const [inspecting, setInspecting] = useState(false);
  // Read by the grid's DOM listeners, which outlive any one render.
  const inspectedRef = useRef<InspectedCell | null>(null);
  inspectedRef.current = inspected;
  const workbookError = i18nT("Could not render the workbook.");
  const renderError = i18nT("Failed to render the workbook.");
  // A ref, not a dependency: the caller's handler identity must not
  // remount the whole Univer instance.
  const onWorkbookReadyRef = useRef(onWorkbookReady);
  onWorkbookReadyRef.current = onWorkbookReady;

  useEffect(() => {
    if (!containerRef.current) return;
    let cancelled = false;
    let univer: { dispose: () => void } | null = null;
    let lifecycleSub: { dispose: () => void } | null = null;
    let selectionSub: { dispose: () => void } | null = null;
    const container = containerRef.current;
    // Univer refuses an edit before any cancellable event fires, so a
    // double-click on a cell or Enter opens the selected cell instead.
    const openSelected = () => {
      if (inspectedRef.current) setInspecting(true);
    };
    const onDoubleClick = (event: MouseEvent) => {
      // Headers, scrollbars and the sheet tabs are not cells.
      if (event.target instanceof HTMLCanvasElement) openSelected();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Enter") openSelected();
    };
    container.addEventListener("dblclick", onDoubleClick);
    container.addEventListener("keydown", onKeyDown);
    let readyCleanup: (() => void) | undefined;
    setBooting(true);
    setError(null);

    (async () => {
      try {
        const [
          { createUniver, defaultTheme, mergeLocales },
          presetMod,
          localeBundle,
        ] = await Promise.all([
          import("./univerFactory"),
          import("@univerjs/preset-sheets-core"),
          loadUniverLocale(locale),
          import("@univerjs/preset-sheets-core/lib/index.css"),
        ]);
        if (cancelled || !containerRef.current) return;
        const built = createUniver({
          locale: localeBundle.code as never,
          locales: {
            [localeBundle.code]: mergeLocales(localeBundle.messages as never),
          },
          theme: defaultTheme,
          presets: [
            presetMod.UniverSheetsCorePreset({
              container: containerRef.current,
              header: false,
              toolbar: false,
              formulaBar: false,
              // Keep the footer: it holds the sheet tab bar, so a multi-sheet
              // workbook is navigable in the read-only preview.
              footer: undefined,
              contextMenu: false,
              disableAutoFocus: true,
              // "Number stored as text" offers a fix a read-only reader cannot
              // make, and table dates such as 2026-10-19 are text by design.
              sheets: { disableForceStringAlert: true },
            }),
          ],
        });
        if (cancelled) {
          built.univer.dispose();
          return;
        }
        univer = built.univer;
        const id =
          (typeof snapshot.id === "string" && snapshot.id) ||
          "preview-workbook";
        const seed = exactBounds
          ? { ...snapshot, id }
          : normalizeSpreadsheetWorkbookBounds({ ...snapshot, id }, id);
        const workbook = built.univerAPI.createWorkbook(seed as never);
        if (!workbook) {
          setError(workbookError);
        } else {
          // Lock the workbook to read-only. setEditable flips Univer's
          // WorkbookEditablePermission so the engine itself refuses every
          // mutation (cell entry, paste, double-click-to-edit, sheet
          // structure) — hiding the toolbar only removes the chrome. But
          // Univer's permission-init controller re-derives that point from the
          // authz service asynchronously after the unit mounts, clobbering a
          // single up-front call, so re-assert it once each render/steady
          // lifecycle stage lands (and immediately, for the pre-render window).
          const api = built.univerAPI;
          const lock = () => workbook.setEditable(false);
          lock();
          lifecycleSub = api.addEvent(
            api.Event.LifeCycleChanged,
            ({ stage }) => {
              if (
                stage === api.Enum.LifecycleStages.Rendered ||
                stage === api.Enum.LifecycleStages.Steady
              ) {
                lock();
              }
            },
          );
          // The lock makes Univer answer an edit attempt with "The range is
          // protected". A read-only grid is for reading, so that dialog is
          // off: selecting a cell shows it in the inspector instead.
          api.setPermissionDialogVisible(false);
          selectionSub = api.addEvent(
            api.Event.SelectionChanged,
            ({ worksheet, selections }) => {
              const range = selections[0];
              if (!range) return;
              const current = inspectedRef.current;
              if (
                current?.row === range.startRow &&
                current.columnIndex === range.startColumn
              )
                return;
              setInspected(
                readCell(worksheet, range.startRow, range.startColumn, headerRow),
              );
            },
          );
          const onReady = onWorkbookReadyRef.current;
          if (onReady) {
            const unitId = workbook.getId();
            const applyCellData: ApplyWorkbookCellData = (subUnitId, cellValue) => {
              built.univerAPI.syncExecuteCommand(presetMod.SetRangeValuesMutation.id, {
                unitId,
                subUnitId,
                cellValue,
              });
            };
            readyCleanup =
              onReady(built.univerAPI, workbook, applyCellData) ?? undefined;
          }
        }
        setBooting(false);
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error
              ? err.message
              : renderError,
          );
          setBooting(false);
        }
      }
    })();

    return () => {
      cancelled = true;
      try {
        readyCleanup?.();
      } catch {
        /* caller cleanup failed; still dispose the workbook */
      }
      container.removeEventListener("dblclick", onDoubleClick);
      container.removeEventListener("keydown", onKeyDown);
      for (const sub of [lifecycleSub, selectionSub]) {
        try {
          sub?.dispose();
        } catch {
          /* unsubscribed already */
        }
      }
      try {
        univer?.dispose();
      } catch {
        /* disposed already */
      }
    };
  }, [exactBounds, headerRow, locale, renderError, snapshot, workbookError]);

  return (
    <div className="ph-no-capture flex h-full w-full flex-col">
      <CellInspector
        cell={inspected}
        open={inspecting}
        onOpenChange={setInspecting}
      />
      <div className="relative min-h-0 w-full flex-1">
      <div ref={containerRef} className="h-full w-full" />
      {booting && !error && (
        <div className="absolute inset-0 flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nT("Rendering spreadsheet…")}
        </div>
      )}
      {error && (
        <div className="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-destructive">
          {error}
        </div>
      )}
      </div>
    </div>
  );
}
