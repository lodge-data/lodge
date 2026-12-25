import { apiFetch } from "@/api/client";

import { entityRead, forgetEntityReads, ENTITY_READ_SHARE_MS } from "./entityReadCache";

import {
  ENTITY_PANEL_RELATIONSHIP_LIMIT,
  ENTITY_SUMMARY_RELATIONSHIP_LIMIT,
  networkEntityDetailPath,
} from "./entityDetailPaths";
import type { EntityDetail } from "./types";

/**
 * How long one entity-detail answer serves every reader of the same entity.
 *
 * A click on a map mark opens the summary card AND re-reads the mark's route
 * plan, and the two effects do not land in the same commit: production logs
 * showed the same entity fetched twice, a second apart, on every click. The
 * detail read is the slow part of opening a card (policy, markings, profile,
 * relationships), so paying it twice was the whole cost of the card doubled.
 *
 * Short on purpose. It only has to cover one gesture's fan-out; anything
 * longer would hand a live invalidation a stale route.
 */
export const ENTITY_DETAIL_SHARE_MS = ENTITY_READ_SHARE_MS;

/**
 * The entity-detail read, shared across readers for a moment. Same path, same
 * promise: two components asking for the same entity within
 * ``ENTITY_DETAIL_SHARE_MS`` get one request. A failed read is forgotten at
 * once so a retry is a real retry.
 *
 * No abort signal, deliberately: a shared promise cannot be cancelled by one
 * of its readers without taking the answer away from the others. Readers
 * that unmount ignore the result the way they already did.
 */
export function readEntityDetail(
  entityId: string,
  projectId: string,
  options: {
    relationshipLimit: number;
    includeRelationships?: boolean;
    includeMetrics?: boolean;
  },
  now: number = Date.now(),
): Promise<EntityDetail> {
  const path = networkEntityDetailPath(entityId, projectId, options);
  return entityRead<EntityDetail>(path, now);
}

/**
 * The entity's own fields without the parts that read every edge: no
 * relationship window and no per-caller degree. This is what a click needs
 * first (the summary card's properties, the selected object's route), and on
 * a hub it answers in the time any other entity does. Readers that also show
 * relationships or a degree ask ``readEntityDetail`` for them separately, so
 * the card renders its fields without waiting on them.
 */
export function readEntitySummary(
  entityId: string,
  projectId: string,
  now: number = Date.now(),
): Promise<EntityDetail> {
  return readEntityDetail(
    entityId,
    projectId,
    {
      relationshipLimit: ENTITY_SUMMARY_RELATIONSHIP_LIMIT,
      includeRelationships: false,
      includeMetrics: false,
    },
    now,
  );
}

/**
 * The detail panel's read, in two stages that run at once.
 *
 * The summary (the entity's own fields, no relationship window, no degree)
 * answers in the time any entity does and is usually already shared from the
 * card that opened the panel, so ``onSummary`` fills the panel at once. The
 * full read ranks and counts every edge, which on production took 15-20 s on
 * a hub; it is what this resolves with, and a summary that lands after it is
 * dropped. A summary failure is not reported: the full read reports its own,
 * and its answer supersedes the summary either way.
 */
export async function readEntityDetailStaged({
  entityId,
  projectId,
  includeMetrics,
  signal,
  onSummary,
}: {
  entityId: string;
  projectId: string;
  includeMetrics: boolean;
  signal: AbortSignal;
  onSummary: (summary: EntityDetail) => void;
}): Promise<EntityDetail> {
  let settled = false;
  void readEntitySummary(entityId, projectId)
    .then((summary) => {
      if (!settled && !signal.aborted) onSummary(summary);
    })
    .catch(() => undefined);
  try {
    return await apiFetch<EntityDetail>(
      networkEntityDetailPath(entityId, projectId, {
        relationshipLimit: ENTITY_PANEL_RELATIONSHIP_LIMIT,
        includeMetrics,
      }),
      { signal },
    );
  } finally {
    settled = true;
  }
}

/** A read that ended because a newer read scope superseded it (a live
 *  refresh, a branch switch). Not a failure of the entity: the refreshed
 *  pane reads it again. */
export function isSupersededRead(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** What was on screen, marked as the final answer: no more links coming. */
export function settledDetail(detail: EntityDetail): EntityDetail {
  return { ...detail, detail_status: "hydrated" };
}

/** Test seam: start the next test with nothing remembered. */
export function forgetEntityDetailReads(): void {
  forgetEntityReads();
}
