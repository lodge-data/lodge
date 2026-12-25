import { isRecord } from "./mappingConfigValues";

const RELATIONSHIP_STAGE = "deterministic_relationship_projection";

/** One relationship reference the last run could not link. */
export interface UnresolvedTargetSample {
  relationshipType: string;
  /** The values the row named; absent for a target in another project. */
  identity: Record<string, string> | null;
  /** Why it stayed unresolved, as the run reported it. */
  reason: string | null;
}

export interface UnresolvedTargetSummary {
  count: number;
  samples: UnresolvedTargetSample[];
}

function record(value: unknown): Record<string, unknown> | null {
  return isRecord(value) ? value : null;
}

/**
 * The unresolved references a run's relationship stage reported: a total and
 * the run's own sample of them. Null when the stage reported none.
 */
export function unresolvedTargetSummary(
  stageStatuses: Record<string, unknown> | null | undefined,
): UnresolvedTargetSummary | null {
  const details = record(record(stageStatuses?.[RELATIONSHIP_STAGE])?.details);
  if (!details) return null;
  const count = Number(details.unresolved_targets ?? 0);
  const raw = Array.isArray(details.unresolved_target_samples)
    ? details.unresolved_target_samples
    : [];
  const samples = raw.flatMap((item): UnresolvedTargetSample[] => {
    const sample = record(item);
    if (!sample) return [];
    const identity = record(sample.target_identity);
    return [
      {
        relationshipType: String(sample.relationship_type ?? ""),
        identity: identity
          ? Object.fromEntries(
              Object.entries(identity).map(([key, value]) => [key, String(value)]),
            )
          : null,
        reason: typeof sample.reason === "string" ? sample.reason : null,
      },
    ];
  });
  return count > 0 || samples.length > 0
    ? { count: Math.max(count, samples.length), samples }
    : null;
}
