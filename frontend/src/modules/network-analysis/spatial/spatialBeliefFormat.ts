import { defineSourceText } from "@/lib/i18n";
import type { SpatialBeliefEvidence } from "./spatialBeliefTypes";

export function spatialEvidenceSourceLabel(
  evidence: SpatialBeliefEvidence,
  index: number,
): string {
  const locator = evidence.source_locator;
  const identity = locator?.identity;
  if (identity && typeof identity === "object") {
    const label = (identity as Record<string, unknown>).label;
    if (typeof label === "string" && label.trim()) return label;
  }
  const kind = locator?.kind;
  return typeof kind === "string" && kind.trim()
    ? kind.replaceAll("_", " ")
    : defineSourceText("Observation {value0}", { value0: index + 1 });
}
