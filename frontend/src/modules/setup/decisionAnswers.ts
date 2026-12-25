import type { InputRequest, InputRequestOption } from "./api";

export interface ExampleTable {
  columns: { key: string; label: string }[];
  rows: Record<string, unknown>[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Cell text for any JSON value. Never truncated: long values wrap. */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

/** Read ``payload.examples`` (a list of flat objects, optionally labelled by
 * ``payload.columns``) into a table. Returns null when nothing is renderable. */
export function exampleTable(
  payload: InputRequest["payload"],
): ExampleTable | null {
  const raw = payload.examples;
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const rows = raw.map((item) =>
    isRecord(item) ? item : { value: item as unknown },
  );
  const declared = Array.isArray(payload.columns)
    ? payload.columns.flatMap((column) => {
        if (typeof column === "string") return [{ key: column, label: column }];
        if (isRecord(column) && typeof column.key === "string") {
          return [
            {
              key: column.key,
              label:
                typeof column.label === "string" ? column.label : column.key,
            },
          ];
        }
        return [];
      })
    : [];
  const columns =
    declared.length > 0
      ? declared
      : [...new Set(rows.flatMap((row) => Object.keys(row)))].map((key) => ({
          key,
          label: key,
        }));
  return columns.length === 0 ? null : { columns, rows };
}

export function sameValue(left: unknown, right: unknown): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

/** Index of the option preselected by ``default_value``, or -1. */
export function defaultOptionIndex(
  options: readonly InputRequestOption[],
  defaultValue: unknown,
): number {
  if (defaultValue === null || defaultValue === undefined) return -1;
  return options.findIndex((option) => sameValue(option.value, defaultValue));
}
