import { defineSourceText } from "@/lib/i18n";
/**
 * Shared helpers for the repeated ``prop`` query param (``key:op:value``
 * grammar) accepted by the network graph, entity, and workspace
 * endpoints. The network filter panel and the workspace entity filters
 * must serialize identically, so the wire format lives here once.
 */

/**
 * One applied property filter, keyed by property name. ``kind`` mirrors
 * the facet that produced it: ``multi`` carries selected values,
 * ``range`` / ``daterange`` carry min/max bounds (numbers or ISO date
 * strings).
 */
export interface PropertyFilterValue {
  kind: "multi" | "range" | "daterange";
  values?: string[];
  min?: number | string | null;
  max?: number | string | null;
}

/**
 * Serialize applied property filters into the backend's repeated ``prop``
 * wire format (``key:op:value``). ``:`` and ``,`` are structural delimiters,
 * so every key/value part is percent-encoded; the backend unquotes each part
 * after splitting. Keys are sorted so the output doubles as a stable
 * equality/cache token.
 */
export function serializePropertyFilterParams(
  propertyFilters: Record<string, PropertyFilterValue> | undefined,
): string[] {
  if (!propertyFilters) return [];
  const encode = encodeURIComponent;
  const params: string[] = [];
  for (const key of Object.keys(propertyFilters).sort()) {
    const filter = propertyFilters[key];
    if (!filter) continue;
    if (filter.kind === "multi") {
      const values = (filter.values ?? []).filter((value) => value.length > 0);
      if (values.length === 0) continue;
      params.push(`${encode(key)}:in:${values.map(encode).join(",")}`);
      continue;
    }
    const hasMin =
      filter.min !== null && filter.min !== undefined && filter.min !== "";
    const hasMax =
      filter.max !== null && filter.max !== undefined && filter.max !== "";
    if (hasMin && hasMax) {
      params.push(
        `${encode(key)}:between:${encode(String(filter.min))}:${encode(String(filter.max))}`,
      );
    } else if (hasMin) {
      params.push(`${encode(key)}:gte:${encode(String(filter.min))}`);
    } else if (hasMax) {
      params.push(`${encode(key)}:lte:${encode(String(filter.max))}`);
    }
  }
  return params;
}

function decodePart(part: string): string | null {
  try {
    return decodeURIComponent(part);
  } catch {
    return null;
  }
}

const DATE_BOUND = /^\d{4}-\d{2}-\d{2}/;

function boundsKind(
  min: string | null,
  max: string | null,
): "range" | "daterange" {
  return DATE_BOUND.test(min ?? max ?? "") ? "daterange" : "range";
}

/**
 * Parse repeated ``prop`` params back into applied filter state — the
 * inverse of :func:`serializePropertyFilterParams` for every shape it
 * emits, plus ``eq`` (a single-value ``in``) so hand-written URLs keep
 * working. Malformed entries are dropped rather than surfaced: the URL
 * is user-editable input, not trusted state.
 */
export function parsePropertyFilterParams(
  params: readonly string[],
): Record<string, PropertyFilterValue> {
  const filters: Record<string, PropertyFilterValue> = {};
  for (const param of params) {
    const parts = param.split(":");
    if (parts.length < 3) continue;
    const key = decodePart(parts[0]);
    if (!key) continue;
    const op = parts[1];
    if (op === "in" || op === "eq") {
      if (parts.length !== 3) continue;
      const values = parts[2]
        .split(",")
        .map(decodePart)
        .filter((value): value is string => value !== null && value.length > 0);
      if (values.length === 0) continue;
      filters[key] = { kind: "multi", values };
    } else if (op === "between") {
      if (parts.length !== 4) continue;
      const min = decodePart(parts[2]);
      const max = decodePart(parts[3]);
      if (!min || !max) continue;
      filters[key] = { kind: boundsKind(min, max), min, max };
    } else if (op === "gte" || op === "lte") {
      if (parts.length !== 3) continue;
      const bound = decodePart(parts[2]);
      if (!bound) continue;
      filters[key] =
        op === "gte"
          ? { kind: boundsKind(bound, null), min: bound, max: null }
          : { kind: boundsKind(null, bound), min: null, max: bound };
    }
  }
  return filters;
}

/** Human-readable one-liner for an applied filter (chips, tooltips). */
export function propertyFilterSummary(
  key: string,
  value: PropertyFilterValue,
): string {
  if (value.kind === "multi") {
    return `${key}: ${(value.values ?? []).join(", ")}`;
  }
  const hasMin =
    value.min !== null && value.min !== undefined && value.min !== "";
  const hasMax =
    value.max !== null && value.max !== undefined && value.max !== "";
  if (hasMin && hasMax) return defineSourceText("{value0}: {value1} to {value2}", { value0: key, value1: value.min, value2: value.max });
  if (hasMin) return defineSourceText("{value0}: at least {value1}", { value0: key, value1: value.min });
  return defineSourceText("{value0}: at most {value1}", { value0: key, value1: value.max });
}
