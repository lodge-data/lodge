import { describe, expect, it } from "vitest";
import {
  buildSpreadsheetPresenceOverlays,
  buildSpreadsheetRangeOverlays,
  formatSpreadsheetPresenceActivity,
  formatSpreadsheetSelection,
  normalizeSpreadsheetPresenceActivity,
  normalizeSpreadsheetPresenceSelection,
  normalizeSpreadsheetPresenceScrollState,
  peersEditingSelection,
  selectionForSpreadsheetPresencePublish,
  selectionForSpreadsheetPresencePeer,
  spreadsheetSelectionFromPresenceActivity,
  spreadsheetSelectionFromUniverSelection,
  spreadsheetSelectionFromUniverSelections,
  type SpreadsheetPresenceActivity,
  type SpreadsheetPresencePeer,
  type SpreadsheetPresenceSelection,
} from "../src/modules/spreadsheet/presenceOverlay";

describe("spreadsheet presence overlay helpers", () => {
  it("normalizes and formats peer selections", () => {
    expect(
      normalizeSpreadsheetPresenceSelection({
        sheetId: "sheet1",
        startRow: 4,
        startColumn: 27,
        endRow: 2,
        endColumn: 26,
      }),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 2,
      startColumn: 26,
      endRow: 4,
      endColumn: 27,
    });
    expect(
      formatSpreadsheetSelection({
        sheetId: "sheet1",
        startRow: 2,
        startColumn: 26,
        endRow: 4,
        endColumn: 27,
      }),
    ).toBe("AA3:AB5");
    expect(
      normalizeSpreadsheetPresenceSelection({
        sheetId: "sheet1",
        startRow: -1,
        startColumn: 0,
        endRow: 0,
        endColumn: 0,
      }),
    ).toBeNull();
  });

  it("normalizes live Univer scroll state", () => {
    expect(
      normalizeSpreadsheetPresenceScrollState({
        offsetX: 12.5,
        offsetY: 4,
        sheetViewStartColumn: 2,
        sheetViewStartRow: 7,
      }),
    ).toEqual({
      offsetX: 12.5,
      offsetY: 4,
      sheetViewStartColumn: 2,
      sheetViewStartRow: 7,
    });
    expect(
      normalizeSpreadsheetPresenceScrollState({
        offsetX: 0,
        offsetY: 0,
        sheetViewStartColumn: -1,
        sheetViewStartRow: 0,
      }),
    ).toBeNull();
  });

  it("normalizes and formats active editing awareness", () => {
    expect(
      normalizeSpreadsheetPresenceActivity({
        kind: "editing",
        sheetId: "sheet1",
        row: 6,
        column: 2,
      }),
    ).toEqual({
      kind: "editing",
      sheetId: "sheet1",
      row: 6,
      column: 2,
    });
    expect(
      formatSpreadsheetPresenceActivity({
        kind: "editing",
        sheetId: "sheet1",
        row: 6,
        column: 2,
      }),
    ).toBe("C7");
    expect(
      normalizeSpreadsheetPresenceActivity({
        kind: "editing",
        sheetId: "sheet1",
        row: -1,
        column: 2,
      }),
    ).toBeNull();
  });

  it("extracts the last Univer selection for the active sheet", () => {
    expect(
      spreadsheetSelectionFromUniverSelections(
        [
          { range: { startRow: 0, startColumn: 0, endRow: 0, endColumn: 0 } },
          { range: { startRow: 3, startColumn: 2, endRow: 4, endColumn: 5 } },
        ],
        "sheet1",
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 3,
      startColumn: 2,
      endRow: 4,
      endColumn: 5,
    });
  });

  it("prefers Univer's active primary selection over stale trailing ranges", () => {
    expect(
      spreadsheetSelectionFromUniverSelections(
        [
          {
            range: { startRow: 8, startColumn: 3, endRow: 8, endColumn: 3 },
            primary: {
              actualRow: 8,
              actualColumn: 3,
              startRow: 8,
              startColumn: 3,
              endRow: 8,
              endColumn: 3,
            },
          },
          {
            range: { startRow: 0, startColumn: 0, endRow: 0, endColumn: 0 },
            primary: null,
          },
        ],
        "sheet1",
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 8,
      startColumn: 3,
      endRow: 8,
      endColumn: 3,
    });
  });

  it("extracts Univer's current last selection object", () => {
    expect(
      spreadsheetSelectionFromUniverSelection(
        {
          range: { startRow: 5, startColumn: 4, endRow: 6, endColumn: 5 },
          primary: {
            actualRow: 5,
            actualColumn: 4,
            startRow: 5,
            startColumn: 4,
            endRow: 5,
            endColumn: 4,
          },
        },
        "sheet1",
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 5,
      startColumn: 4,
      endRow: 6,
      endColumn: 5,
    });
  });

  it("suppresses boot-time selection publication until the user interacts", () => {
    const selection = {
      sheetId: "sheet1",
      startRow: 0,
      startColumn: 0,
      endRow: 0,
      endColumn: 0,
    };

    expect(selectionForSpreadsheetPresencePublish(selection, false)).toBeNull();
    expect(selectionForSpreadsheetPresencePublish(selection, true)).toEqual(
      selection,
    );
  });

  it("builds clipped visible overlays from workbook metrics", () => {
    const overlays = buildSpreadsheetPresenceOverlays({
      activeSheetId: "sheet1",
      canvasFrame: { left: 10, top: 20, width: 300, height: 180 },
      workbookSnapshot: workbookSnapshot(),
      peers: [
        peer({
          sheetId: "sheet1",
          startRow: 1,
          startColumn: 1,
          endRow: 2,
          endColumn: 2,
        }),
        peer({
          sheetId: "other-sheet",
          startRow: 1,
          startColumn: 1,
          endRow: 1,
          endColumn: 1,
        }),
      ],
    });

    expect(overlays).toHaveLength(1);
    expect(overlays[0]).toMatchObject({
      clientId: 1,
      left: 140,
      top: 40,
      width: 170,
      height: 48,
      label: "Ada B2:C3",
      activity: null,
    });
  });

  it("renders active editing awareness at the edited cell", () => {
    const overlays = buildSpreadsheetPresenceOverlays({
      activeSheetId: "sheet1",
      canvasFrame: { left: 10, top: 20, width: 300, height: 180 },
      workbookSnapshot: workbookSnapshot(),
      peers: [
        peer(
          {
            sheetId: "sheet1",
            startRow: 3,
            startColumn: 2,
            endRow: 3,
            endColumn: 2,
          },
          {
            kind: "editing",
            sheetId: "sheet1",
            row: 1,
            column: 1,
          },
        ),
      ],
    });

    expect(overlays).toHaveLength(1);
    expect(overlays[0]).toMatchObject({
      left: 140,
      top: 40,
      width: 90,
      height: 24,
      label: "Ada editing B2",
      activity: {
        kind: "editing",
        sheetId: "sheet1",
        row: 1,
        column: 1,
      },
    });
  });

  it("anchors overlays to the live viewport scroll state", () => {
    const overlays = buildSpreadsheetPresenceOverlays({
      activeSheetId: "sheet1",
      canvasFrame: { left: 10, top: 20, width: 300, height: 180 },
      workbookSnapshot: workbookSnapshot(),
      scrollState: {
        offsetX: 0,
        offsetY: 12,
        sheetViewStartColumn: 0,
        sheetViewStartRow: 5,
      },
      peers: [
        peer({
          sheetId: "sheet1",
          startRow: 6,
          startColumn: 1,
          endRow: 6,
          endColumn: 1,
        }),
      ],
    });

    expect(overlays).toHaveLength(1);
    expect(overlays[0]).toMatchObject({
      left: 140,
      top: 52,
      width: 90,
      height: 24,
    });
  });

  it("scales overlay geometry with the live sheet zoom ratio", () => {
    const overlays = buildSpreadsheetPresenceOverlays({
      activeSheetId: "sheet1",
      canvasFrame: { left: 10, top: 20, width: 600, height: 360 },
      workbookSnapshot: workbookSnapshot(),
      zoomRatio: 1.5,
      peers: [
        peer({
          sheetId: "sheet1",
          startRow: 1,
          startColumn: 1,
          endRow: 2,
          endColumn: 2,
        }),
      ],
    });

    expect(overlays).toHaveLength(1);
    expect(overlays[0]).toMatchObject({
      left: 205,
      top: 50,
      width: 270,
      height: 72,
    });
  });

  it("scales live scroll offsets when the sheet is zoomed", () => {
    const overlays = buildSpreadsheetPresenceOverlays({
      activeSheetId: "sheet1",
      canvasFrame: { left: 10, top: 20, width: 600, height: 360 },
      workbookSnapshot: workbookSnapshot(),
      zoomRatio: 1.5,
      scrollState: {
        offsetX: 0,
        offsetY: 12,
        sheetViewStartColumn: 0,
        sheetViewStartRow: 5,
      },
      peers: [
        peer({
          sheetId: "sheet1",
          startRow: 6,
          startColumn: 1,
          endRow: 6,
          endColumn: 1,
        }),
      ],
    });

    expect(overlays).toHaveLength(1);
    expect(overlays[0]).toMatchObject({
      left: 205,
      top: 68,
      width: 135,
      height: 36,
    });
  });

  it("anchors range overlays to the same scroll and zoom geometry", () => {
    const overlays = buildSpreadsheetRangeOverlays({
      activeSheetId: "sheet1",
      canvasFrame: { left: 10, top: 20, width: 600, height: 360 },
      workbookSnapshot: workbookSnapshot(),
      zoomRatio: 1.5,
      scrollState: {
        offsetX: 0,
        offsetY: 12,
        sheetViewStartColumn: 0,
        sheetViewStartRow: 5,
      },
      ranges: [
        {
          id: "chart-1",
          sheetId: "sheet1",
          title: "Close",
          startRow: 6,
          startColumn: 1,
          endRow: 10,
          endColumn: 4,
        },
      ],
    });

    expect(overlays).toHaveLength(1);
    expect(overlays[0]).toMatchObject({
      id: "chart-1",
      title: "Close",
      left: 205,
      top: 68,
      width: 405,
      height: 180,
    });
  });

  it("finds peers actively editing the local selection", () => {
    const localSelection = {
      sheetId: "sheet1",
      startRow: 5,
      startColumn: 1,
      endRow: 7,
      endColumn: 3,
    };
    const editingPeer = peer(null, {
      kind: "editing",
      sheetId: "sheet1",
      row: 6,
      column: 2,
    });
    const otherSheetPeer = {
      ...peer(null, {
        kind: "editing",
        sheetId: "other-sheet",
        row: 6,
        column: 2,
      }),
      clientId: 2,
      userId: "grace",
      name: "Grace",
    };
    const selectingPeer = {
      ...peer(localSelection),
      clientId: 3,
      userId: "linus",
      name: "Linus",
    };

    expect(
      peersEditingSelection(
        [editingPeer, otherSheetPeer, selectingPeer],
        localSelection,
      ),
    ).toEqual([editingPeer]);
  });

  it("uses active editing as the jump target before the last selection", () => {
    const activity = {
      kind: "editing",
      sheetId: "sheet1",
      row: 6,
      column: 2,
    } satisfies SpreadsheetPresenceActivity;
    expect(selectionForSpreadsheetPresencePeer(peer(null, activity))).toEqual(
      spreadsheetSelectionFromPresenceActivity(activity),
    );
  });
});

function peer(
  selection: SpreadsheetPresenceSelection | null,
  activity: SpreadsheetPresenceActivity | null = null,
): SpreadsheetPresencePeer {
  return {
    clientId: 1,
    userId: "ada",
    name: "Ada",
    color: "#3b82f6",
    selection,
    activity,
  };
}

function workbookSnapshot(): Record<string, unknown> {
  return {
    sheets: {
      sheet1: {
        id: "sheet1",
        rowHeader: { width: 40 },
        columnHeader: { height: 20 },
        defaultColumnWidth: 90,
        defaultRowHeight: 24,
        scrollLeft: 0,
        scrollTop: 24,
        cellData: {},
      },
    },
  };
}
