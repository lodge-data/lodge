import { matchingCells, valueTexts, type TrailPath } from "./trailModel";
import { rowSelectorKey, type RowOriginCell } from "./rowOriginApi";
import { trailRoots } from "./trailModel";
import type { ValueSource } from "./valueSourceModel";

export interface TrailColumns {
  names: string[];
  recorded: boolean;
}

/** Follow recorded expression dependencies; value matches are explicitly separate. */
export function columnsAlongTrail(
  path: TrailPath,
  sources: readonly ValueSource[],
  label: string,
): Map<string, TrailColumns> {
  const result = new Map<string, TrailColumns>();
  const first = path.hops[0];
  if (!first || first.load.status !== "ready") return result;
  const source = sources.find((item) =>
    trailRoots([item]).some((root) => rowSelectorKey(root) === first.key),
  );
  const cells = first.load.data.row?.cells ?? [];
  const declared = source?.columns ?? [];
  let names = declared.length
    ? declared
    : matchingCells(cells, new Set([label.trim().toLowerCase()])).map(
        (cell) => cell.column,
      );
  let recorded = declared.length > 0;
  let texts = valueTexts(cells, names);
  for (let index = 0; index < path.hops.length; index += 1) {
    const hop = path.hops[index];
    result.set(hop.key, { names, recorded });
    const next = path.hops[index + 1];
    if (!next || hop.load.status !== "ready" || next.load.status !== "ready")
      break;
    const dependencies = hop.load.data.column_sources ?? {};
    recorded =
      names.length > 0 &&
      names.every((name) => Object.hasOwn(dependencies, name));
    names = recorded
      ? [
          ...new Set(
            names
              .flatMap((name) => dependencies[name])
              .filter(
                (ref) =>
                  ref.table_id === next.selector.tableId &&
                  (!ref.row_id ||
                    ref.row_id ===
                      (next.load.status === "ready"
                        ? next.load.data.row?.row_id
                        : null)) &&
                  (!ref.transaction_id ||
                    ref.transaction_id === next.selector.transactionId),
              )
              .map((ref) => ref.column),
          ),
        ]
      : matchingCells(next.load.data.row?.cells ?? [], texts).map(
          (cell) => cell.column,
        );
    texts = valueTexts(next.load.data.row?.cells ?? [], names);
  }
  return result;
}

/**
 * The cells of a row that hold the value: the columns the trail followed into
 * this row, or, where column lineage was not recorded, cells with the value's text.
 */
export function focusedCells(
  cells: readonly RowOriginCell[],
  focus: TrailColumns | undefined,
  texts: ReadonlySet<string>,
): RowOriginCell[] {
  if (!focus) return matchingCells(cells, texts);
  const names = new Set(focus.names);
  return cells.filter((cell) => names.has(cell.column));
}
