import type { GraphProjectionMeta } from "./graph-types";

/**
 * Whether a projection build is what the viewer is waiting for.
 *
 * A fresh projection already shows the current graph. A rebuild queued or
 * running behind it (a debounced write that changed nothing visible, say) is
 * background maintenance, so it never makes a fresh projection read as busy.
 */
export function projectionExecutionActive(
  projection: GraphProjectionMeta | null | undefined,
): boolean {
  if (!projection || projection.status === "fresh") return false;
  const status = projection.execution?.status;
  return status === "queued" || status === "running";
}

/** The projection badge text, or null when no badge applies. */
export function projectionLabel(
  projection: GraphProjectionMeta | null | undefined,
): string | null {
  if (!projection || projection.status === "filtered") return null;
  if (projection.status === "fresh") return "Projection fresh";
  if (projectionExecutionActive(projection)) {
    return projection.execution?.status === "queued"
      ? "Projection queued"
      : "Projection running";
  }
  if (projection.execution?.status === "dead_letter") {
    return "Projection failed";
  }
  if (projection.status === "stale") return "Projection stale";
  return "Projection missing";
}

/**
 * Whether the badge spins.
 *
 * `recomputing` is the viewer's own recompute request in flight. Otherwise
 * only a stale or missing projection with a build actually queued or running
 * spins; a stale projection being served with no build behind it, or one
 * whose build dead-lettered, stays still so its retry remains usable.
 */
export function projectionBusy(
  projection: GraphProjectionMeta | null | undefined,
  recomputing: boolean,
): boolean {
  return recomputing || projectionExecutionActive(projection);
}
