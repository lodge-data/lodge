/**
 * What the entity's type declares about each profile value, for display.
 *
 * Mirrors the backend write path (``backend/modules/ontology/property_writes``):
 * which properties are time-varying (including the two coordinates of a lat_lon
 * geo binding marked temporal), and whether a stored value is already what a
 * write would store for its declared type. Stored values are never rewritten,
 * so a value saved before the type declared it can disagree, and the profile
 * flags it instead of hiding it.
 */

import { isUndatedType } from "@/modules/ontology-studio/propertyDefinitions";

export interface DeclaredProperty {
  name: string;
  type: string;
  required?: boolean;
  temporal?: boolean;
  integer?: boolean;
  enum_values?: string[] | null;
}

export interface TypeSchema {
  properties: Map<string, DeclaredProperty>;
  temporal: Set<string>;
}

interface EffectiveType {
  name: string;
  properties?: Array<Record<string, unknown>>;
  extras?: { geo_binding?: Record<string, unknown> };
}

export function typeSchemaFor(
  types: EffectiveType[] | undefined,
  entityType: string | undefined,
): TypeSchema | null {
  const row = types?.find((candidate) => candidate.name === entityType);
  if (!row) return null;
  const properties = new Map<string, DeclaredProperty>();
  for (const raw of row.properties ?? []) {
    if (typeof raw.name !== "string" || typeof raw.type !== "string") continue;
    properties.set(raw.name, {
      name: raw.name,
      type: raw.type,
      required: raw.required === true,
      temporal: raw.temporal === true,
      integer: raw.integer === true,
      enum_values: Array.isArray(raw.enum_values)
        ? raw.enum_values.filter((v): v is string => typeof v === "string")
        : null,
    });
  }
  const temporal = new Set(
    [...properties.values()]
      .filter((p) => p.temporal && !isUndatedType(p.type))
      .map((p) => p.name),
  );
  const geo = row.extras?.geo_binding;
  if (geo && geo.kind === "lat_lon" && geo.temporal === true) {
    for (const axis of [geo.lat_property, geo.lon_property]) {
      if (typeof axis === "string" && axis) temporal.add(axis);
    }
  }
  return { properties, temporal };
}

const NUMBER = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;
const DATE = /^\d{4}(-(0[1-9]|1[0-2])(-\d{2})?)?$/;
const DATETIME = /^\d{4}-\d{2}-\d{2}T/;

export type ValueProblem =
  | "number_as_text"
  | "not_number"
  | "not_whole"
  | "not_boolean"
  | "not_date"
  | "not_url"
  | "not_enum"
  | "not_geometry"
  | "not_text";

/** Why a stored value does not match its declared type, or ``null``. */
export function storedValueProblem(
  definition: DeclaredProperty,
  value: unknown,
): ValueProblem | null {
  if (value === null || value === undefined) return null;
  switch (definition.type) {
    case "number":
      if (typeof value !== "number" || !Number.isFinite(value)) {
        return typeof value === "string" && NUMBER.test(value.trim())
          ? "number_as_text"
          : "not_number";
      }
      return definition.integer && !Number.isInteger(value)
        ? "not_whole"
        : null;
    case "boolean":
      return typeof value === "boolean" ? null : "not_boolean";
    case "date":
      if (typeof value !== "string") return "not_date";
      return (DATE.test(value) && calendarDateExists(value)) ||
        (DATETIME.test(value) && calendarDateExists(value.slice(0, 10)) && !Number.isNaN(Date.parse(value)))
        ? null
        : "not_date";
    case "url":
      return typeof value === "string" && /^https?:\/\/[^\s/]+\S*$/i.test(value)
        ? null
        : "not_url";
    case "enum":
      return typeof value === "string" &&
        (definition.enum_values ?? []).includes(value)
        ? null
        : "not_enum";
    case "geometry":
      return typeof value === "string" ? null : "not_geometry";
    case "json":
      // Any JSON value is what a json property stores.
      return null;
    default:
      return typeof value === "string" ? null : "not_text";
  }
}

/** Reject normalized overflow dates such as February 30. */
function calendarDateExists(value: string): boolean {
  if (value.length < 10) return true;
  const [year, month, day] = value.split("-").map(Number);
  const parsed = new Date(0);
  parsed.setUTCFullYear(year, month - 1, day);
  return parsed.getUTCFullYear() === year && parsed.getUTCMonth() === month - 1 && parsed.getUTCDate() === day;
}

export interface DatedPoint {
  value: unknown;
  valid_from: string | null;
  valid_to: string | null;
  timestamp: string;
}

/** Whether the value that holds since ``at`` was recorded with that start
 *  date. False means ``at`` is only when it was observed: the profile then
 *  reads it "as of" that day and never presents it as a start. */
export function isRecordedStart(points: DatedPoint[], at: string): boolean {
  const instant = Date.parse(at);
  return points.some(
    (point) => point.valid_from !== null && Date.parse(point.valid_from) === instant,
  );
}
