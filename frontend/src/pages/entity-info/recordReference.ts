import { isUuidLike } from "@/modules/workspace/assetKindLocatorBuild";

/** The record id a property value holds: a single UUID string, or null. */
export function recordIdOf(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return isUuidLike(trimmed) ? trimmed.toLowerCase() : null;
}
