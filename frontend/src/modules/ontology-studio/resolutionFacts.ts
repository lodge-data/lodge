// Reading a recorded decision snapshot or a live entity profile as labelled
// facts, shared by the match review dialog and its record comparison.

export function flattenFacts(
  value: unknown,
  prefix = "",
): Array<[string, unknown]> {
  if (Array.isArray(value)) {
    // An empty list reads like any other empty value.
    if (!value.length) return prefix ? [[prefix, null]] : [];
    // A list of plain values reads as one value, not a row per item.
    if (value.every((item) => item === null || typeof item !== "object")) {
      return prefix
        ? [[prefix, value.map((item) => displayValue(item)).join(", ")]]
        : [];
    }
    return value.flatMap((item, index) =>
      flattenFacts(item, `${prefix || "item"} ${index + 1}`),
    );
  }
  if (value && typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .sort(([left], [right]) => left.localeCompare(right))
      .flatMap(([key, item]) =>
        flattenFacts(item, prefix ? `${prefix}.${key}` : key),
      );
  }
  return prefix ? [[prefix, value]] : [];
}

export function humanizePath(value: string): string {
  return value
    .split(".")
    .map((part) => part.replaceAll("_", " "))
    .join(" · ");
}

export function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}
