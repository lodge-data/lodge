import type { useI18n } from "@/lib/i18n";
import type { RowOrigin } from "./rowOriginApi";
import { focusedCells, type TrailColumns } from "./trailColumns";
import type { TrailHop, TrailPath } from "./trailModel";

type Translate = ReturnType<typeof useI18n>["t"];

/** What one trail says at a glance: where the value started and how far it travelled. */
export interface TrailSummary {
  /** The spreadsheet the value was read from, when the trail reaches one. */
  sheet: {
    fileName: string;
    row: number | null;
    /** Addresses of the cells that hold the value, as "F30". */
    cells: string[];
  } | null;
  /** Transforms and pipeline steps the value passed through; syncs are not steps. */
  steps: number;
}

function readyOrigin(hop: TrailHop | undefined): RowOrigin | null {
  return hop?.load.status === "ready" ? hop.load.data : null;
}

/** The step count and starting cells of a trail, read from the rows it has loaded. */
export function summarizeTrail(
  path: TrailPath,
  focused: ReadonlyMap<string, TrailColumns>,
  texts: ReadonlySet<string>,
): TrailSummary {
  const origins = path.hops.map(readyOrigin).filter((origin) => origin !== null);
  const steps = origins.filter(
    (origin) => origin.producer && origin.producer.kind !== "connector",
  ).length;
  const top = path.hops.at(-1);
  const last = readyOrigin(top);
  if (path.end.kind !== "sheet" || !top || !last?.sheet) {
    return { sheet: null, steps };
  }
  const cells = focusedCells(last.row?.cells ?? [], focused.get(top.key), texts)
    .map((cell) => cell.address)
    .filter((address): address is string => Boolean(address));
  return {
    sheet: { fileName: last.sheet.file_name, row: last.sheet.row, cells },
    steps,
  };
}

/** Where on the sheet a trail starts, as "F30", "B7, C7" or "Row 12". */
export function sheetPlace(
  sheet: NonNullable<TrailSummary["sheet"]>,
  i18nT: Translate,
): string {
  if (sheet.cells.length) return sheet.cells.join(", ");
  if (sheet.row) return i18nT("Row {value0}", { value0: sheet.row });
  return sheet.fileName || i18nT("Untitled spreadsheet");
}
