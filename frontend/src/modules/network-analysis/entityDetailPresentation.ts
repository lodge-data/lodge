import { getActiveLocale } from "@/lib/i18n";

import type { EntityDetail } from "./types";

export function formatEntityMetric(value: unknown): string {
  if (typeof value !== "number" || Number.isNaN(value)) return "0";
  if (Math.abs(value) >= 1) return value.toLocaleString(getActiveLocale());
  if (value === 0) return "0";
  return value.toPrecision(3);
}

export function formatWindowedEntityCount(
  value: number,
  hasMore: boolean,
): string {
  return `${formatEntityCount(value)}${hasMore ? "+" : ""}`;
}

export function formatEntityCount(value: number): string {
  return Number.isFinite(value) ? value.toLocaleString(getActiveLocale()) : "0";
}

export function relationshipActiveAt(
  relationship: EntityDetail["relationships"][number],
  asOfEpochSeconds: number,
): boolean {
  const validFrom = relationshipEpochSeconds(relationship.valid_from);
  const validTo = relationshipEpochSeconds(relationship.valid_to);
  return (
    (validFrom === null || validFrom <= asOfEpochSeconds) &&
    (validTo === null || validTo >= asOfEpochSeconds)
  );
}

function relationshipEpochSeconds(
  value: string | number | null | undefined,
): number | null {
  if (typeof value === "number") return value;
  if (typeof value !== "string") return null;
  const epochMilliseconds = Date.parse(value);
  return Number.isNaN(epochMilliseconds) ? null : epochMilliseconds / 1000;
}

/** What the detail header says about the entity's type: its registry name,
 *  mark and color, as the entity read reports them. */
export interface EntityDetailHeaderType {
  name: string;
  displayName?: string | null;
  icon?: string | null;
  color?: string | null;
}

const HEX_COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;

/** The type's declared color when it is a hex color, else null. The value is
 *  spliced into inline ``color-mix`` styles, so anything that is not a plain
 *  hex color is dropped rather than trusted to every write path upstream. */
export function entityTypeColor(type: EntityDetailHeaderType): string | null {
  const color = type.color?.trim();
  return color && HEX_COLOR.test(color) ? color : null;
}

/** The type as a reader says it: the registry's display name, else the type
 *  key with its underscores read as spaces. */
export function entityTypeDisplayLabel(type: EntityDetailHeaderType): string {
  return type.displayName?.trim() || type.name.replace(/_/g, " ");
}
