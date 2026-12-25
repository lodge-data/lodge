import { UUID_PATTERN } from "@/modules/app-workspace/appRuntimeContext";
import {
  parseAggregateHow,
  parseValueRef,
  valueLabel,
  type AggregateHow,
  type ValueMenuRequest,
  type ValueRef,
} from "../../../../../sdks/typescript/src/value_refs";

export type { AggregateHow, ValueMenuRequest, ValueRef };

/** The most inputs one derived value may list. A larger list is refused
 *  whole rather than shown in part. */
export const MAX_VALUE_MENU_REFS = 100_000;
/** Frame coordinates past this are not a pointer position. */
const MAX_COORDINATE = 1_000_000;

const isUuid = (id: string) => UUID_PATTERN.test(id);

function coordinate(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && Math.abs(value) <= MAX_COORDINATE
    ? value
    : null;
}

/**
 * Re-derives a value-menu request that crossed a frame boundary. The frame
 * runs app code, so every reference is checked here: ids must be UUIDs, a
 * reference names an entity or a relationship (never both), and a property
 * name stays within what Lodge's provenance reads accept. One bad reference
 * refuses the whole request, so the menu never shows part of a value's
 * inputs as if it were all of them. How a derived value was computed must be
 * a valid description too; the shown value is kept only as short plain text.
 */
export function parseValueMenuRequest(
  data: unknown,
):
  | { ok: true; request: ValueMenuRequest }
  | { ok: false; reason: "malformed" | "too_many_refs"; count?: number } {
  if (!data || typeof data !== "object") return { ok: false, reason: "malformed" };
  const message = data as Record<string, unknown>;
  const x = coordinate(message.x);
  const y = coordinate(message.y);
  if (x === null || y === null || !Array.isArray(message.refs) || message.refs.length === 0) {
    return { ok: false, reason: "malformed" };
  }
  if (message.refs.length > MAX_VALUE_MENU_REFS) {
    return { ok: false, reason: "too_many_refs", count: message.refs.length };
  }
  const refs: ValueRef[] = [];
  for (const item of message.refs) {
    const ref = parseValueRef(item, isUuid);
    if (!ref) return { ok: false, reason: "malformed" };
    refs.push(ref);
  }
  let how: AggregateHow | null = null;
  if (message.how !== undefined && message.how !== null) {
    how = parseAggregateHow(message.how);
    if (!how) return { ok: false, reason: "malformed" };
  }
  const label = valueLabel(message.label);
  const value =
    typeof message.value === "number" && Number.isFinite(message.value) ? message.value : null;
  return {
    ok: true,
    request: {
      x,
      y,
      refs,
      derived: message.derived === true,
      ...(how ? { how } : {}),
      ...(label ? { label } : {}),
      ...(value !== null ? { value } : {}),
    },
  };
}
