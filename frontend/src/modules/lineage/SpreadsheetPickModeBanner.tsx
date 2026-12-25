import { IconCheck, IconX } from "@tabler/icons-react";
import { useMemo } from "react";
import type { MutableRefObject } from "react";
import { Button } from "@/components/ui/button";
import { formatSpreadsheetSelection } from "@/modules/spreadsheet/presenceOverlay";
import type { SpreadsheetPresenceSelection } from "@/modules/spreadsheet/useSpreadsheetPresence";
import type { PickModeContext } from "./usePickMode";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface Props {
  pickMode: PickModeContext;
  /** Current Univer selection, sourced from the local presence
   * publisher in ``SpreadsheetWorkspace``. ``null`` when the user
   * hasn't clicked into the sheet yet. */
  selection: SpreadsheetPresenceSelection | null;
  /** Ref to the Univer workbook snapshot getter -- needed to resolve
   * ``sheetId`` (Univer's internal id) into the sheet ``name``
   * (display string) that the locator URL grammar requires in the locator
   * payload. */
  workbookSnapshotRef: MutableRefObject<(() => Record<string, unknown>) | null>;
}

/** Read the sheet's display name from a Univer workbook snapshot.
 *
 * Univer's selection events carry only the internal ``sheetId``, but
 * the spreadsheet locator grammar serializes the sheet's display
 * ``name``. The snapshot's ``sheets[sheetId].name`` is the link. We
 * fall back to ``sheetId`` itself if the lookup fails so the picker
 * never gets stuck on a sheet that lacks a snapshotted name --
 * worst-case the cited locator carries a non-display string, which is
 * still a valid round-trippable identifier.
 */
function sheetNameFor(
  sheetId: string,
  snapshotRef: Props["workbookSnapshotRef"],
): string {
  const snapshot = snapshotRef.current?.();
  const sheets = (snapshot as { sheets?: Record<string, unknown> } | undefined)
    ?.sheets;
  if (sheets && typeof sheets === "object") {
    const sheet = (sheets as Record<string, unknown>)[sheetId];
    if (sheet && typeof sheet === "object") {
      const name = (sheet as { name?: unknown }).name;
      if (typeof name === "string" && name.length > 0) return name;
    }
  }
  return sheetId;
}

/** Click-to-pick banner that replaces the older
 * ``SpreadsheetCellPickerBanner`` (which asked users to *type* the
 * sheet name and an A1-notation range). The only thing a user wants
 * to do here is click cells in the actual sheet, so this banner reads
 * Univer's current selection live from ``publishSelection`` and
 * surfaces a one-click Cite button.
 *
 * Single-cell selections serialize as ``{sheet, cell_addresses}``;
 * multi-cell rectangles serialize as ``{sheet, range}``. Both shapes
 * pass the URL grammar validation. We never produce
 * ``cell_addresses`` of length > 1 here — Univer's primary selection
 * is a single rectangle, so multi-cell discrete picks aren't
 * reachable through this UI (the URL grammar still supports them, so
 * a deep-link landing on this workspace can render multi-cell
 * selections fine).
 */
export function SpreadsheetPickModeBanner({
  pickMode,
  selection,
  workbookSnapshotRef,
}: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // Derive the display string + locator payload from the live
  // selection. Memoized so unrelated re-renders don't rebuild the
  // strings on every parent-state churn.
  //
  // Two locator shapes ship from this banner:
  // 1) ``citedAsset.kind === "spreadsheet_workspace"`` -- normal case
  //    where the user is citing this very spreadsheet. We emit
  //    ``{sheet, cell_addresses}`` for a single cell, or
  //    ``{sheet, range}`` for a multi-cell rectangle.
  // 2) ``citedAsset.kind === "datatable"`` -- the datatable pick
  //    redirector landed us here. The user is *really* picking rows
  //    of the underlying table; we map the selected row indices
  //    onto datatable row_ids (1-based, matching the URL grammar).
  const targetKind = pickMode.citedAsset.kind;
  const view = useMemo(() => {
    if (!selection) return null;
    const sheetName = sheetNameFor(selection.sheetId, workbookSnapshotRef);
    const range = formatSpreadsheetSelection(selection); // "A1" or "A1:C5"
    const isSingleCell =
      selection.startRow === selection.endRow &&
      selection.startColumn === selection.endColumn;
    if (targetKind === "datatable") {
      // Bound spreadsheets keep row order from the source datatable,
      // so spreadsheet row N (0-indexed) maps to datatable row_id
      // N+1 (1-based, matching the URL grammar's row_ids). Capped at
      // the locator grammar's MAX_ROW_IDS (100) so a multi-row selection that
      // overflows still produces a valid locator instead of failing
      // server-side.
      const MAX_ROW_IDS = 100;
      const rowCount = selection.endRow - selection.startRow + 1;
      const rowIds: number[] = [];
      for (let r = selection.startRow; r <= selection.endRow; r++) {
        rowIds.push(r + 1);
        if (rowIds.length >= MAX_ROW_IDS) break;
      }
      const locator: Record<string, unknown> = { row_ids: rowIds };
      const previewLabel =
        rowCount === 1
          ? defineSourceText("row {value0}", { value0: rowIds[0] })
          : rowCount <= MAX_ROW_IDS
            ? defineSourceText("rows {value0}–{value1}", { value0: rowIds[0], value1: rowIds[rowIds.length - 1] })
            : defineSourceText("rows {value0}–{value1} (capped)", { value0: rowIds[0], value1: rowIds[0] + MAX_ROW_IDS - 1 });
      return {
        sheetName,
        range,
        locator,
        isSingleCell,
        kind: "rows" as const,
        rowCount,
        previewLabel,
      };
    }
    const locator: Record<string, unknown> = isSingleCell
      ? { sheet: sheetName, cell_addresses: [range] }
      : { sheet: sheetName, range };
    return {
      sheetName,
      range,
      locator,
      isSingleCell,
      kind: "cells" as const,
      rowCount: selection.endRow - selection.startRow + 1,
      previewLabel: `${sheetName}!${range}`,
    };
  }, [selection, workbookSnapshotRef, targetKind]);

  const handleCite = () => {
    if (!view) return;
    void pickMode.completePick(view.locator);
  };

  return (
    <div
      className="flex flex-wrap items-center gap-2 border-b selection-tint px-3 py-2 text-sm"
      data-testid="pick-mode-banner"
      role="status"
    >
      {i18nRich(
        "<tag1> Pick mode — {value0} <tag0> {value1} </tag0>. </tag1> <tag2> {value2} </tag2>",
        {
          value0:
            targetKind === "datatable"
              ? i18nT("click row headers to cite rows as ")
              : i18nT("click a cell or drag a range, then Cite as "),
          value1: pickMode.edgeType,
          tag0: (chunks) => (
            <code className="rounded bg-background px-1 py-0.5 text-xs">
              {chunks}
            </code>
          ),
          tag1: (chunks) => <span className="mr-auto">{chunks}</span>,
          value2: view ? view.previewLabel : i18nT("(no selection)"),
          tag2: (chunks) => (
            <span
              className="rounded border border-border bg-background/80 px-2 py-1 font-mono text-xs"
              data-testid="pick-mode-selection-preview"
            >
              {chunks}
            </span>
          ),
        },
      )}
      <Button
        size="sm"
        variant="default"
        onClick={handleCite}
        disabled={!view}
        data-testid="pick-mode-apply"
      >
        <IconCheck className="h-3.5 w-3.5" />
        {view
          ? view.kind === "rows"
            ? view.rowCount === 1
              ? i18nT("Cite row")
              : i18nT("Cite {value0} rows", { value0: view.rowCount })
            : view.isSingleCell
              ? i18nT("Cite cell {value0}", { value0: view.range })
              : i18nT("Cite range {value0}", { value0: view.range })
          : i18nT("Cite selection")}
      </Button>
      <Button
        size="sm"
        variant="ghost"
        onClick={pickMode.cancel}
        data-testid="pick-mode-cancel"
      >
        <IconX className="h-3.5 w-3.5" />
        {i18nT("Cancel")}
      </Button>
    </div>
  );
}
