import type * as Types from "./ontology_types.js";

type Invalid = (message: string) => never;

const TRANSITION_OPTIONS = [
  "dimension",
  "sequence",
  "values",
  "orderBy",
  "countBy",
  "rows",
  "limit",
  "cursor",
];
const BIN_BOUNDS = ["gt", "gte", "lt", "lte"] as const;

function record(value: unknown, name: string, allowed: readonly string[], fail: Invalid) {
  if (value == null || typeof value !== "object" || Array.isArray(value)) {
    fail(`${name} must be an object.`);
  }
  const result = value as Record<string, unknown>;
  for (const key of Object.keys(result)) {
    if (!allowed.includes(key)) fail(`Unknown ${name} option: ${key}`);
  }
  return result;
}

function text(value: unknown, name: string, fail: Invalid): string {
  if (typeof value !== "string" || !value) fail(`${name} must be a non-empty string.`);
  return value;
}

function texts(value: unknown, name: string, fail: Invalid): string[] {
  if (value == null) return [];
  if (!Array.isArray(value)) fail(`${name} must be a list of strings.`);
  return value.map((item, index) => text(item, `${name}[${index}]`, fail));
}

function countBy(value: unknown, fail: Invalid): Record<string, unknown>[] {
  if (value == null) return [];
  if (!Array.isArray(value)) fail("transitions.countBy must be a list.");
  return value.map((raw, index) => {
    const name = `transitions.countBy[${index}]`;
    const item = record(raw, name, ["field", "bins", "change"], fail);
    if (item.change != null && typeof item.change !== "boolean") {
      fail(`${name}.change must be a boolean.`);
    }
    const bins =
      item.bins == null
        ? undefined
        : (() => {
            if (!Array.isArray(item.bins)) fail(`${name}.bins must be a list.`);
            return item.bins.map((rawBin, binIndex) => {
              const binName = `${name}.bins[${binIndex}]`;
              const bin = record(rawBin, binName, ["key", ...BIN_BOUNDS], fail);
              const result: Record<string, unknown> = { key: text(bin.key, `${binName}.key`, fail) };
              for (const bound of BIN_BOUNDS) {
                if (bin[bound] == null) continue;
                if (typeof bin[bound] !== "number" || !Number.isFinite(bin[bound])) {
                  fail(`${binName}.${bound} must be a finite number.`);
                }
                result[bound] = bin[bound];
              }
              return result;
            });
          })();
    return {
      field: text(item.field, `${name}.field`, fail),
      ...(bins == null ? {} : { bins }),
      ...(item.change ? { change: true } : {}),
    };
  });
}

/**
 * The wire form of `historySummary.projection.transitions`. Shapes and types are
 * checked here; the server validates the rest (dimension in groupBy, requested
 * properties, window order) and answers 422 with the reason.
 */
export function transitionsRequest(value: unknown, fail: Invalid): Record<string, unknown> {
  const options = record(value, "transitions", TRANSITION_OPTIONS, fail);
  const sequence =
    options.sequence == null
      ? undefined
      : (() => {
          const raw = record(options.sequence, "transitions.sequence", ["start", "end"], fail);
          return {
            start: text(raw.start, "transitions.sequence.start", fail),
            end: text(raw.end, "transitions.sequence.end", fail),
          };
        })();
  if (options.orderBy != null && options.orderBy !== "start" && options.orderBy !== "end") {
    fail("transitions.orderBy must be start or end.");
  }
  if (options.rows != null && !["none", "moves", "all"].includes(String(options.rows))) {
    fail("transitions.rows must be none, moves, or all.");
  }
  if (
    options.limit != null &&
    (typeof options.limit !== "number" ||
      !Number.isInteger(options.limit) ||
      options.limit < 1 ||
      options.limit > 25_000)
  ) {
    fail("transitions.limit must be an integer from 1 to 25000.");
  }
  return {
    dimension: text(options.dimension, "transitions.dimension", fail),
    ...(sequence == null ? {} : { sequence }),
    values: texts(options.values, "transitions.values", fail),
    ...(options.orderBy == null ? {} : { order_by: options.orderBy }),
    count_by: countBy(options.countBy, fail),
    ...(options.rows == null ? {} : { rows: options.rows }),
    ...(options.limit == null ? {} : { limit: options.limit }),
    ...(options.cursor == null
      ? {}
      : { cursor: text(options.cursor, "transitions.cursor", fail) }),
  };
}

/** The response's `summary_transitions`, with camelCase keys and the rows as returned. */
export function decodeTransitions(value: unknown): Types.SummaryTransitions | undefined {
  if (value == null || typeof value !== "object") return undefined;
  const raw = value as Record<string, unknown>;
  return {
    dimension: String(raw.dimension ?? ""),
    windows: (raw.windows as string[]) ?? [],
    values: (raw.values as string[]) ?? [],
    pairs: (raw.pairs as Types.SummaryTransitionPair[]) ?? [],
    within: (raw.within as Types.SummaryTransitions["within"]) ?? [],
    countBy: (raw.count_by as string[]) ?? [],
    countColumns: (raw.count_columns as string[]) ?? [],
    counts: (raw.counts as Types.SummaryTransitionCount[]) ?? [],
    membershipCounts: (raw.membership_counts as Types.SummaryTransitionMembershipCount[]) ?? [],
    rowColumns: (raw.row_columns as string[]) ?? [],
    rows: (raw.rows as Types.SummaryTransitionRow[]) ?? [],
    rowCount: Number(raw.row_count ?? 0),
    hasMore: raw.has_more === true,
    nextCursor: typeof raw.next_cursor === "string" ? raw.next_cursor : null,
  };
}
