import type { AssetKind } from "@/modules/workspace/api";
import { getActiveLocale, defineSourceText } from "@/lib/i18n";

export function labelFromKey(key: string): string {
  return key
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function compactRows(
  rows: Array<[key: string, label: string, value: unknown]>,
): { key: string; label: string; value: string }[] {
  return rows
    .map(([key, label, value]) => ({ key, label, value: displayValue(value) }))
    .filter((row) => row.value.length > 0);
}

export function previewFailureMessage(kind: AssetKind, err: unknown): string {
  if (kind === "datatable") {
    return defineSourceText("Source row is unavailable for this table snapshot.");
  }
  return err instanceof Error ? err.message : defineSourceText("Preview failed");
}

export function displayValue(value: unknown): string {
  if (value == null) return "";
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  return summarizeValue(value);
}

export function summarizeValue(value: unknown): string {
  if (value == null) return "";
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return "None";
    const named = value
      .map((item) => readableObjectName(item))
      .filter((item): item is string => item !== null)
      .slice(0, 4);
    return named.length > 0
      ? `${value.length.toLocaleString(getActiveLocale())} items: ${named.join(", ")}${
          value.length > named.length ? ", ..." : ""
        }`
      : `${value.length.toLocaleString(getActiveLocale())} items`;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return "None";
    const readable = entries
      .map(
        ([key, entryValue]) =>
          `${readableLabel(key)}: ${summarizeScalar(entryValue)}`,
      )
      .slice(0, 4);
    return readable.join("; ");
  }
  return "";
}

function summarizeScalar(value: unknown): string {
  if (value == null) return "none";
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  if (Array.isArray(value))
    return `${value.length.toLocaleString(getActiveLocale())} items`;
  if (typeof value === "object") {
    const name = readableObjectName(value);
    return (
      name ??
      `${Object.keys(value as Record<string, unknown>).length.toLocaleString(getActiveLocale())} fields`
    );
  }
  return "";
}

function readableObjectName(value: unknown): string | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  for (const key of ["display_name", "name", "label", "title"]) {
    if (typeof record[key] === "string" && record[key].length > 0) {
      return record[key];
    }
  }
  return null;
}

function readableLabel(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
