export function pushStringPart(
  parts: string[],
  value: unknown,
  prefix?: string,
) {
  if (typeof value !== "string" || value.length === 0) return;
  if (isOpaqueIdentifier(value)) {
    if (prefix) parts.push(`selected ${prefix}`);
    return;
  }
  parts.push(prefix ? `${prefix} ${value}` : value);
}

export function pushShortId(parts: string[], label: string, value: unknown) {
  if (typeof value !== "string" || value.length === 0) return;
  parts.push(`selected ${label}`);
}

export function pushRowKeyPart(parts: string[], value: unknown) {
  if (typeof value !== "string" || value.length === 0) return;
  if (isOpaqueIdentifier(value)) {
    parts.push("selected row");
    return;
  }
  parts.push(`row ${value}`);
}

export function pushSpanPart(
  parts: string[],
  locator: Record<string, unknown>,
) {
  if (
    isPositiveInt(locator.start_offset) &&
    isPositiveInt(locator.end_offset)
  ) {
    parts.push(`chars ${locator.start_offset}-${locator.end_offset}`);
  }
}

export function isPositiveInt(value: unknown, min = 0): value is number {
  return Number.isInteger(value) && typeof value === "number" && value >= min;
}

export function isOpaqueIdentifier(value: string): boolean {
  return (
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
      value,
    ) || /^[a-f0-9]{24,}$/i.test(value)
  );
}

export function jsonFallback(locator: Record<string, unknown>): string | null {
  if (Object.keys(locator).length === 0) return null;
  return "Recorded location";
}
