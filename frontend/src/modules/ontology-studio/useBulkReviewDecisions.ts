import { useCallback, useRef, useState } from "react";
import { toast } from "sonner";

import { useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";

import {
  BULK_BATCH_SIZE,
  bulkDecideExtractionReviews,
} from "./extractionReviewApi";

export interface BulkProgress {
  decision: "accept" | "reject";
  done: number;
  total: number;
}

/**
 * Decide many documents in server-sized batches, reporting progress after
 * each batch. ``stop`` ends the run after the batch in flight.
 */
export function useBulkReviewDecisions(
  projectId: string,
  onFinished: () => void,
) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [progress, setProgress] = useState<BulkProgress | null>(null);
  const stopped = useRef(false);

  const run = useCallback(
    async (decision: "accept" | "reject", ids: string[]) => {
      if (ids.length === 0) return;
      const approved = await confirm({
        title:
          decision === "accept"
            ? i18nT("{count, plural, one {Accept # document?} other {Accept # documents?}}", { count: ids.length })
            : i18nT("{count, plural, one {Reject # document?} other {Reject # documents?}}", { count: ids.length }),
        description:
          decision === "accept"
            ? i18nT(
                "Every extracted entity and relation in them is written to the graph.",
              )
            : i18nT("Nothing from them is written to the graph."),
        confirmLabel: decision === "accept" ? i18nT("Accept") : i18nT("Reject"),
        variant: decision === "reject" ? "destructive" : "default",
      });
      if (!approved) return;
      stopped.current = false;
      setProgress({ decision, done: 0, total: ids.length });
      const failures: string[] = [];
      let done = 0;
      try {
        for (let start = 0; start < ids.length; start += BULK_BATCH_SIZE) {
          if (stopped.current) break;
          const batch = ids.slice(start, start + BULK_BATCH_SIZE);
          const { results } = await bulkDecideExtractionReviews(
            projectId,
            batch,
            decision,
          );
          for (const result of results) {
            if (result.error) failures.push(result.error);
          }
          done += batch.length;
          setProgress({ decision, done, total: ids.length });
        }
        const succeeded = done - failures.length;
        if (failures.length > 0) {
          toast.error(
            i18nT("{value0} decided, {value1} failed: {value2}", {
              value0: succeeded,
              value1: failures.length,
              value2: failures[0],
            }),
          );
        } else {
          toast.success(
            decision === "accept"
              ? i18nT("{count, plural, one {Accepted # document} other {Accepted # documents}}", { count: succeeded })
              : i18nT("{count, plural, one {Rejected # document} other {Rejected # documents}}", { count: succeeded }),
          );
        }
      } catch (cause) {
        toast.error(
          cause instanceof Error ? cause.message : i18nT("Decision failed"),
        );
      } finally {
        setProgress(null);
        onFinished();
      }
    },
    [confirm, i18nT, onFinished, projectId],
  );

  const stop = useCallback(() => {
    stopped.current = true;
  }, []);

  return { progress, run, stop };
}
