/** JSON text that holds an object or array, parsed for display. */

export type JsonValue =
  string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

/** Parses text that holds a JSON object or array; anything else is null. */
export function parseJsonContainer(
  text: string,
): JsonValue[] | Record<string, JsonValue> | null {
  const trimmed = text.trim();
  if (!(trimmed.startsWith("{") || trimmed.startsWith("["))) return null;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    return parsed !== null && typeof parsed === "object"
      ? (parsed as JsonValue[] | Record<string, JsonValue>)
      : null;
  } catch {
    return null;
  }
}
