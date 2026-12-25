import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { apiReadScope } from "@/api/readScope";
import { entityRead, prepareEntityReads } from "./entityReadCache";
import { readEntityDetail, readEntitySummary } from "./entityDetailReads";
import { ENTITY_SUMMARY_RELATIONSHIP_LIMIT, networkEntityBriefPath } from "./entityDetailPaths";
import {
  resolveNodeSummaryCard,
  summaryCardEnabled,
  type NodeSummaryCardOptions,
} from "./nodeSummaryCard";
import type { EntityTypeCardEntry } from "./useEntityTypeCards";

import { NodeCardIntentContext as Intent } from "./nodeCardIntent";

/** Prepare only the mark under a resting pointer, through the same governed reads as a click. */
export function NodeCardPrefetch({ projectId, options, typeCards, children }: {
  projectId: string | null;
  options: NodeSummaryCardOptions | null;
  typeCards: ReadonlyMap<string, EntityTypeCardEntry>;
  children: ReactNode;
}) {
  const preparing = useRef<Promise<void> | null>(null);
  const intent = useMemo(() => {
    let pending: ReturnType<typeof setTimeout> | undefined;
    let previous: string | null = null;
    let started = 0;
    const schedule = (id: string | null, entityType?: string) => {
      const key = id ? `${apiReadScope()}:${id}` : null;
      if (key === previous && Date.now() - started < 1_500) return;
      clearTimeout(pending);
      previous = key;
      started = Date.now();
      if (!id || !projectId || !summaryCardEnabled(options)) return;
      const scope = apiReadScope();
      pending = setTimeout(() => {
        if (scope !== apiReadScope()) return;
        const prepare = async () => {
          const summary = readEntitySummary(id, projectId);
          const type = entityType ?? (await summary).entity_type;
          if (scope !== apiReadScope()) return;
          const card = resolveNodeSummaryCard(options, type) ?? typeCards.get(type)?.card;
          const reads: Promise<unknown>[] = [summary];
          if (card?.brief) {
            reads.push(entityRead(networkEntityBriefPath(id, projectId, {
              scoreProperty: card.brief.score_property,
              signalDays: card.brief.signal_days,
              glanceProperties: card.brief.glance_properties,
            })));
          }
          if (!card?.brief) {
            reads.push(readEntityDetail(id, projectId, {
              relationshipLimit: ENTITY_SUMMARY_RELATIONSHIP_LIMIT,
              includeMetrics: false,
            }));
          }
          try {
            await prepareEntityReads(reads);
          } finally {
            // One failed section must not release the lane while another runs.
            await Promise.allSettled(reads);
          }
        };
        const run = async () => {
          // Speculation must not fill the request lanes needed by a click.
          // A failed earlier preparation does not prevent the next intent.
          await preparing.current?.catch(() => {});
          if (scope !== apiReadScope() || key !== previous || preparing.current) return;
          const current = prepare();
          preparing.current = current;
          try {
            await current;
          } finally {
            if (preparing.current === current) preparing.current = null;
          }
        };
        // A speculative failure is retried and displayed by the card when opened.
        void run().catch(() => {});
      }, 75);
    };
    return { schedule, cancel: () => { clearTimeout(pending); previous = null; } };
  }, [projectId, options, typeCards]);
  useEffect(() => () => intent.cancel(), [intent]);
  return <Intent.Provider value={intent.schedule}>{children}</Intent.Provider>;
}
