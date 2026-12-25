import { IconCheck, IconX } from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  approvalErrorMessage,
  bulkReviewOperationRuns,
  listPendingOperationRuns,
  type OperationRunBulkReviewAction,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import {
  bulkApprovalSelectionSummary,
  bulkApproveButtonLabel,
  bulkApproveCopy,
  prioritizeApprovalRun,
  pruneSelectedApprovalIds,
  selectedApprovalRuns,
  toggleAllVisibleApprovals,
  visibleApprovalIds,
} from "@/modules/approvals/bulkApprovalModel";
import { OperationReviewCard } from "@/modules/approvals/OperationReviewCard";
import { APPROVALS_REFRESH_EVENT } from "@/modules/approvals/events";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n, defineText } from "@/lib/i18n";

/** The pending-approvals queue: list, bulk select/decide, per-run review
 * cards. Extracted from ProjectApprovalsPage so the same surface can be
 * embedded elsewhere (e.g. the Automation Builder's approvals dialog).
 * The host provides scrolling; pass ``refreshRef`` to trigger a reload
 * from host chrome (the page header's refresh button). */
export function ApprovalsQueue({
  projectId,
  refreshRef,
  requestedRunId,
}: {
  projectId: string;
  refreshRef?: MutableRefObject<(() => void) | null>;
  /** Put the request that opened an embedded queue at the top. */
  requestedRunId?: string;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [runs, setRuns] = useState<OperationRunSummary[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const abortRef = useRef<AbortController | null>(null);

  // Abort + latest-wins (mirrors usePendingApprovalCount): if the host
  // re-renders the queue with a different projectId, a slow earlier
  // response must never land under the newer project's header.
  const refresh = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setErr(null);
    try {
      const next = await listPendingOperationRuns(projectId, {
        signal: controller.signal,
      });
      if (abortRef.current !== controller) return;
      setRuns(next);
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
      if (abortRef.current !== controller) return;
      setErr(approvalErrorMessage(e, "Unable to load pending approvals"));
    } finally {
      if (abortRef.current === controller) setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  useEffect(() => {
    if (!refreshRef) return;
    refreshRef.current = () => void refresh();
    return () => {
      refreshRef.current = null;
    };
  }, [refresh, refreshRef]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSelectedIds((prev) => {
        const next = pruneSelectedApprovalIds(prev, runs);
        return next.size === prev.size ? prev : next;
      });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [runs]);

  // Called by each review card after a decision (approve / reject / request
  // revision): reload the queue and nudge the Approvals-tab badge to re-count
  // now instead of waiting out its poll - the queue just changed.
  const onReviewed = useCallback(async () => {
    await refresh();
    window.dispatchEvent(new Event(APPROVALS_REFRESH_EVENT));
  }, [refresh]);

  const visibleIds = useMemo(() => visibleApprovalIds(runs), [runs]);
  const selectedRuns = useMemo(
    () => selectedApprovalRuns(runs, selectedIds),
    [runs, selectedIds],
  );
  const selectedCount = selectedRuns.length;
  const displayedRuns = useMemo(
    () => prioritizeApprovalRun(runs, requestedRunId),
    [requestedRunId, runs],
  );
  // Named for the selection, or for the visible runs while nothing is
  // selected (the button is disabled then, but still says what it would do).
  const approveButtonLabel = useMemo(
    () =>
      bulkApproveButtonLabel(
        selectedRuns.length > 0 ? selectedRuns : displayedRuns,
      ),
    [displayedRuns, selectedRuns],
  );
  const allVisibleSelected =
    visibleIds.length > 0 && visibleIds.every((id) => selectedIds.has(id));
  const someVisibleSelected = visibleIds.some((id) => selectedIds.has(id));

  const toggleOne = useCallback((runId: string, selected: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (selected) next.add(runId);
      else next.delete(runId);
      return next;
    });
  }, []);

  const toggleAll = useCallback(() => {
    setSelectedIds((prev) => toggleAllVisibleApprovals(prev, runs));
  }, [runs]);

  const submitBulk = useCallback(
    async (action: OperationRunBulkReviewAction) => {
      if (selectedRuns.length === 0) return;
      const summary = bulkApprovalSelectionSummary(selectedRuns);
      const approveCopy =
        action === "approve_execute"
          ? bulkApproveCopy(selectedRuns, summary)
          : null;
      const ok = await confirm(
        approveCopy
          ? {
              title: approveCopy.title,
              description: approveCopy.description,
              confirmLabel: approveCopy.confirmLabel,
            }
          : {
              title: defineText("Reject {value0} operations?", {
                value0: selectedRuns.length,
              }),
              description: defineText("This will cancel {value0}.", {
                value0: summary,
              }),
              confirmLabel: defineText("Reject selected"),
              variant: "destructive" as const,
            },
      );
      if (!ok) return;
      const requestRunIds = selectedRuns.map((run) => run.id);
      const requestRunIdSet = new Set(requestRunIds);
      const previousRuns = runs;
      setRuns(
        (current) =>
          current?.filter((run) => !requestRunIdSet.has(run.id)) ?? current,
      );
      setSelectedIds(new Set());
      try {
        const response = await bulkReviewOperationRuns(
          projectId,
          requestRunIds,
          action,
          Object.fromEntries(
            selectedRuns.flatMap((run) =>
              run.review_version ? [[run.id, run.review_version]] : [],
            ),
          ),
        );
        const failedIds = response.results
          .filter((result) => !result.ok)
          .map((result) => result.run_id);
        await onReviewed();
        if (response.failed > 0) {
          toast.error(
            i18nT("{value0} succeeded, {value1} failed.", {
              value0: response.succeeded,
              value1: response.failed,
            }),
          );
          setSelectedIds(new Set(failedIds));
        } else {
          toast.success(
            approveCopy
              ? i18nT(approveCopy.success(response.succeeded))
              : i18nT("Rejected {value0} operations.", {
                  value0: response.succeeded,
                }),
          );
          setSelectedIds(new Set());
        }
      } catch (e) {
        setRuns(previousRuns);
        setSelectedIds(new Set(requestRunIds));
        toast.error(approvalErrorMessage(e, "Bulk approval action failed"));
      }
    },
    [confirm, i18nT, onReviewed, projectId, runs, selectedRuns],
  );

  return (
    <>
      {err && (
        <div className="mb-4 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          {err}
        </div>
      )}
      {loading && !runs && (
        <div className="text-sm text-muted-foreground">{i18nT("Loading…")}</div>
      )}
      {runs && runs.length === 0 && !err && (
        <div className="mx-auto mt-16 max-w-md rounded-md border border-border bg-card p-5 text-center">
          <div className="font-medium">
            {i18nT("Nothing waiting for approval.")}
          </div>
          <p className="mt-2 text-sm text-muted-foreground">
            {i18nT(
              "When an agent or teammate proposes an operation that needs a human decision, it appears here for you to review, edit, and decide.",
            )}
          </p>
        </div>
      )}
      {runs && runs.length > 0 && (
        <div className="mx-auto flex max-w-3xl flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-background p-2">
            <label className="flex min-w-0 items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="size-4 accent-primary"
                checked={allVisibleSelected}
                ref={(node) => {
                  if (node) {
                    node.indeterminate =
                      someVisibleSelected && !allVisibleSelected;
                  }
                }}
                onChange={toggleAll}
                aria-label={i18nT("Select all visible approvals")}
              />
              <span className="truncate">
                {selectedCount > 0
                  ? i18nT("{value0} selected", { value0: selectedCount })
                  : i18nT("{value0} pending", { value0: runs.length })}
              </span>
            </label>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="default"
                disabled={selectedCount === 0}
                onClick={() => void submitBulk("approve_execute")}
              >
                <IconCheck size={14} />
                {i18nT(approveButtonLabel)}
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={selectedCount === 0}
                onClick={() => void submitBulk("cancel")}
              >
                <IconX size={14} />
                {i18nT("Reject")}
              </Button>
            </div>
          </div>
          {displayedRuns.map((run) => (
            <div key={run.id} className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-4 size-4 shrink-0 accent-primary"
                checked={selectedIds.has(run.id)}
                onChange={(event) =>
                  toggleOne(run.id, event.currentTarget.checked)
                }
                aria-label={i18nT("Select approval for {value0}", {
                  value0:
                    run.operation_display_name ??
                    run.operation_name ??
                    i18nT("operation"),
                })}
              />
              <div className="min-w-0 flex-1">
                <OperationReviewCard run={run} onDone={onReviewed} />
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
