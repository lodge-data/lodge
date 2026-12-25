import type { PersonGroupChange } from "./api";

export type Part = "kept" | "gained" | "lost" | "unseen";

export type MeterParts = Record<Part, number>;

/** How one person's records split after the change: kept, newly seen, lost, never seen. */
export function meterParts(counts: PersonGroupChange): MeterParts {
  const gained = counts.gained.length;
  const lost = counts.lost.length;
  const kept = Math.max(0, counts.after - gained);
  return {
    kept,
    gained,
    lost,
    unseen: Math.max(0, counts.total - kept - gained - lost),
  };
}
