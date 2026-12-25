import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError } from "@/api/response";
import {
  branchApi,
  type BranchChangeQuery,
  type ProjectBranchReview,
  type ProjectBranchRun,
} from "./api";

import { pollBranchRun, RUNNING } from "./pollBranchRun";
const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Branch action failed";

export function useBranchReview(
  branchId: string,
  query: BranchChangeQuery,
  onEnvironmentChanged: () => Promise<unknown>,
) {
  const [review, setReview] = useState<ProjectBranchReview>();
  const [run, setRun] = useState<ProjectBranchRun>();
  const [error, setError] = useState<string>();
  const [pollError, setPollError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [resolvedQuery, setResolvedQuery] = useState<string>();
  const [revision, setRevision] = useState(0);
  const [pollRevision, setPollRevision] = useState(0);
  const mutation = useRef(false);
  const alive = useRef(true);
  const onChanged = useRef(onEnvironmentChanged);
  useEffect(() => {
    onChanged.current = onEnvironmentChanged;
  }, [onEnvironmentChanged]);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const queryKey = JSON.stringify(query);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(undefined);
      void branchApi
        .review(
          branchId,
          JSON.parse(queryKey) as BranchChangeQuery,
          controller.signal,
        )
        .then((next) => {
          if (controller.signal.aborted) return;
          setReview(next);
          setResolvedQuery(queryKey);
          setRun((current) =>
            current &&
            (!next.latest_run ||
              current.updated_at > next.latest_run.updated_at)
              ? current
              : (next.latest_run ?? undefined),
          );
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) setError(errorMessage(error));
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 150);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [branchId, queryKey, revision]);

  const runId = run && RUNNING.has(run.status) ? run.id : undefined;
  // A run seen running is settled once, however its end arrives: the poll, or
  // a review fetch that read the changes just before the run finished. Either
  // way the changes on screen predate the run, so read them again.
  const watchedRun = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!run) return;
    if (RUNNING.has(run.status)) {
      watchedRun.current = run.id;
      return;
    }
    if (watchedRun.current !== run.id) return;
    watchedRun.current = undefined;
    refresh();
    void onChanged.current().catch((error: unknown) => {
      if (alive.current) setError(errorMessage(error));
    });
  }, [run, refresh]);
  useEffect(() => {
    if (!runId) return;
    return pollBranchRun(
      runId,
      (next) => {
        setRun(next);
        setPollError(undefined);
      },
      (error) => setPollError(errorMessage(error)),
    );
  }, [runId, pollRevision, refresh]);

  const mutate = async (work: () => Promise<unknown>) => {
    if (mutation.current) return;
    mutation.current = true;
    setBusy(true);
    setError(undefined);
    try {
      await work();
      if (alive.current) refresh();
    } catch (error) {
      if (alive.current) setError(errorMessage(error));
    } finally {
      mutation.current = false;
      if (alive.current) setBusy(false);
    }
  };

  const start = (
    action: ProjectBranchRun["action"],
    message?: string,
    selection?: {
      change_ids: string[];
      expected_commit_id: string;
      resolutions?: Record<
        string,
        { keep: "branch" | "main"; main_fingerprint: string }
      >;
    },
    /** Asked when a merge is refused for uncommitted changes: leave them out? */
    confirmLeaveOut?: (count: number) => Promise<boolean>,
    /** Merge only: operator explicitly acknowledged overlap warnings. */
    acknowledgeOverlaps?: boolean,
  ) =>
    mutate(async () => {
      const send = (leaveUncommitted?: number) =>
        acknowledgeOverlaps
          ? branchApi.start(
              branchId,
              action,
              action === "delete",
              message,
              selection,
              leaveUncommitted,
              true,
            )
          : branchApi.start(
              branchId,
              action,
              action === "delete",
              message,
              selection,
              leaveUncommitted,
            );
      let next: ProjectBranchRun;
      try {
        next = await send();
      } catch (error) {
        const count = uncommittedCount(error);
        if (count === undefined || !confirmLeaveOut) throw error;
        // A merge carries commits only: leaving the rest out is the operator's
        // explicit choice, for the exact count the server reported.
        if (!(await confirmLeaveOut(count))) return;
        next = await send(count);
      }
      watchedRun.current = next.id;
      if (alive.current) setRun(next);
    });
  const recoverLeftovers = () =>
    mutate(async () => {
      const next = await branchApi.recoverLeftovers(branchId);
      watchedRun.current = next.id;
      if (alive.current) setRun(next);
    });
  const cancel = () =>
    mutate(async () => {
      if (!run) return;
      const next = await branchApi.cancel(run.id);
      if (alive.current) {
        setRun(next);
        setPollRevision((value) => value + 1);
      }
    });
  return {
    review,
    run,
    error,
    pollError,
    busy,
    loading: loading || (!error && resolvedQuery !== queryKey),
    refresh,
    mutate,
    start,
    recoverLeftovers,
    cancel,
    retryPoll: () => setPollRevision((value) => value + 1),
  };
}

/** The uncommitted count of a merge refused for leaving changes out, if it was. */
export function uncommittedCount(error: unknown): number | undefined {
  if (!(error instanceof ApiRequestError) || error.status !== 409) return undefined;
  const detail = error.rawDetail as { code?: unknown; uncommitted?: unknown } | undefined;
  return detail?.code === "uncommitted_changes" && typeof detail.uncommitted === "number"
    ? detail.uncommitted
    : undefined;
}
