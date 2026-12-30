import { ApiRequestError } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";
import type {
  DeclaredProperty,
  TypeSchema,
} from "@/pages/entity-info/propertySchema";

/** What a person typed for one detail. `since` is used by dated details only. */
export interface FieldDraft {
  value: string;
  since: string;
}

export type FieldDrafts = Record<string, FieldDraft>;

export const EMPTY_FIELD: FieldDraft = { value: "", since: "" };

const COORDINATES = /^([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)$/;

/**
 * Typed text as the write API takes it. The server checks and normalizes every
 * value against its declared type, so numbers stay as typed; only what text
 * cannot say (JSON, a "latitude, longitude" place) is converted here.
 */
export function fieldValue(property: DeclaredProperty, text: string): unknown {
  const value = text.trim();
  if (property.type === "geometry") {
    const pair = COORDINATES.exec(value);
    return pair ? `POINT (${pair[2]} ${pair[1]})` : value;
  }
  if (property.type === "json") return JSON.parse(value);
  return value;
}

export type FieldProblem = "json" | "place";

/**
 * What the browser's own form checks (required, number, date, URL) cannot see
 * in a typed value, or null.
 */
export function fieldProblem(
  property: DeclaredProperty,
  text: string,
): FieldProblem | null {
  const value = text.trim();
  if (!value) return null;
  if (property.type === "json") {
    try {
      JSON.parse(value);
    } catch {
      return "json";
    }
  }
  if (property.type === "geometry") {
    const pair = COORDINATES.exec(value);
    if (
      pair &&
      (Math.abs(Number(pair[1])) > 90 || Math.abs(Number(pair[2])) > 180)
    )
      return "place";
  }
  return null;
}

/** The `properties` of POST /ontology/entities. A blank detail is left out. */
export function itemProperties(
  schema: TypeSchema,
  drafts: FieldDrafts,
): Record<string, unknown> {
  const properties: Record<string, unknown> = {};
  for (const property of schema.properties.values()) {
    const draft = drafts[property.name];
    if (!draft?.value.trim()) continue;
    const value = fieldValue(property, draft.value);
    properties[property.name] = schema.temporal.has(property.name)
      ? { value, valid_from: draft.since }
      : value;
  }
  return properties;
}

/** The existing item a refused create names, when the person may open it. */
export function existingItemId(error: unknown): string | null {
  if (!(error instanceof ApiRequestError) || error.status !== 409) return null;
  const ids = (error.rawDetail as { entity_ids?: unknown } | null)?.entity_ids;
  return Array.isArray(ids) && typeof ids[0] === "string" ? ids[0] : null;
}

/** Plain copy for a failed create. */
export function createErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.status === 403)
      return defineSourceText(
        "You do not have permission to add items in this project.",
      );
    if (error.status === 409)
      return defineSourceText(
        "An item of this kind with this name already exists.",
      );
  }
  return extractErrorMessage(
    error,
    defineSourceText("The item could not be created."),
  );
}
