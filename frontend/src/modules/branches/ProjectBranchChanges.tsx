import {
  IconHistory,
  IconListDetails,
  IconRefresh,
} from "@tabler/icons-react";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { IconAction } from "@/components/ui/icon-action";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import { branchApi, type ProjectBranch, type ProjectBranchRun } from "./api";
import { BranchHistory } from "./BranchHistory";
import { MergeLeftoversBanner } from "./MergeLeftoversBanner";
import { ResolutionRebaseBanner } from "./ResolutionRebaseBanner";
import { useResolutionRebase } from "./useResolutionRebase";
import { MergeVerificationBanner } from "./MergeVerificationBanner";
import { RunProgress } from "./BranchReviewDetails";
import { BranchReviewFooter } from "./BranchReviewFooter";
import { useBranchReview } from "./useBranchReview";
import { RUNNING } from "./pollBranchRun";
import { failedRunChecks, runConfirmation } from "./branchReviewText";
import { BranchChangeFilters } from "./BranchChangeFilters";
import { MergedFilter } from "./BranchChangeMerge";
import { BranchChangeRow } from "./BranchChangeRow";
import { BranchOverlapBanner } from "./BranchOverlapBanner";
import { blockingOverlapChecks, reconcilableChecks } from "./branchReconcilePrompt";
import { BranchRunIssue } from "./BranchRunIssue";
import { useProjectBranch } from "./ProjectBranchContext";

export function ProjectBranchChanges({
  environment,
  onEnvironmentChanged,
  onReconcile,
}: {
  environment: ProjectBranch;
  onEnvironmentChanged: () => Promise<unknown>;
  onReconcile?: (prompt: string) => void;
}) {
  const { t } = useI18n();
  const confirm = useConfirm();
  const confirmationPending = useRef(false);
  const confirmationRevision = useRef(0);
  const { canManage } = useProjectBranch();
  const [search, setSearch] = useState("");
  const [state, setState] = useState("");
  const [kind, setKind] = useState("");
  const [merged, setMerged] = useState(false);
  const [offset, setOffset] = useState(0);
  const [commitId, setCommitId] = useState("");
  const [history, setHistory] = useState(false);
  const [message, setMessage] = useState("");
  const [selectedId, setSelectedId] = useState<string>();
  const query = useMemo(
    () => ({
      limit: 100,
      offset,
      search,
      state,
      ...(merged ? { merged: true } : {}),
      kind,
      ...(commitId ? { commit_id: commitId } : {}),
    }),
    [offset, search, state, kind, merged, commitId],
  );
  const {
    review, run, busy, loading, error, pollError,
    refresh, mutate, start, recoverLeftovers, cancel, retryPoll,
  } = useBranchReview(environment.id, query, onEnvironmentChanged);
  const resolutionRebase = useResolutionRebase(environment.id, refresh);
  const isIdentityResolution = (check: { name?: unknown }) =>
    check.name === "identity_resolution";
  const identityResolutionFailed =
    (run ? failedRunChecks(run).some(isIdentityResolution) : false) ||
    Boolean(
      review?.checks.some(
        (check) => isIdentityResolution(check) && check.status === "failed",
      ),
    );
  const running = Boolean(run && RUNNING.has(run.status));
  const readOnly =
    !canManage || environment.status !== "active" || Boolean(commitId);
  const disabled = busy || running || readOnly || loading || Boolean(error);
  const canDelete =
    canManage && ["active", "merged"].includes(environment.status);
  const deleteDisabled = busy || running || !canDelete;
  useLayoutEffect(() => {
    // Ignore busy state, but invalidate old confirmations when eligibility changes.
    return () => {
      confirmationRevision.current += 1;
    };
  }, [environment.id, environment.status, canManage, commitId, running, loading, error]);
  const selected = review?.changes.find((change) => change.id === selectedId);
  const filter = (set: (value: string) => void, value: string) => {
    set(value);
    setOffset(0);
    setSelectedId(undefined);
  };
  // Open the survivor's change: in place when it is on this page, else by
  // searching the whole branch for its name with every other filter cleared.
  const showSurvivor = (changeId: string, name: string) => {
    if (!review?.changes.some((change) => change.id === changeId)) {
      setSearch(name);
      setState("");
      setKind("");
      setMerged(false);
      setOffset(0);
    }
    setSelectedId(changeId);
  };
  const overlapFindings = reconcilableChecks(review?.checks);
  const overlapCount = blockingOverlapChecks(review?.checks).reduce(
    (sum, item) => sum + (item.count ?? 1),
    0,
  );
  const startRun = async (action: ProjectBranchRun["action"]) => {
    if (action === "delete" ? deleteDisabled : disabled) return;
    if (confirmationPending.current) return;
    confirmationPending.current = true;
    const revision = confirmationRevision.current;
    try {
      if (action === "delete" || action === "merge") {
        const accepted = await confirm(
          runConfirmation(t, action, 0, action === "merge" ? overlapCount : 0),
        );
        if (!accepted || revision !== confirmationRevision.current) return;
      }
      // A merge carries commits only: if the server reports uncommitted
      // changes, leaving them out takes a second, explicit confirmation.
      const leaveOutConfirm =
        action === "merge"
          ? async (count: number) =>
              (await confirm(runConfirmation(t, "merge", count))) &&
              revision === confirmationRevision.current
          : undefined;
      if (action === "merge" && overlapCount > 0) {
        await start(action, undefined, undefined, leaveOutConfirm, true);
      } else {
        await start(
          action,
          action === "commit" ? message.trim() : undefined,
          undefined,
          leaveOutConfirm,
        );
      }
    } finally {
      confirmationPending.current = false;
    }
  };
  return (
    <div
      className="@container flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
      aria-busy={loading}
    >
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b px-3 py-1.5">
        <div className="flex shrink-0 items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
            aria-pressed={!history}
            className={VIEW_TAB}
            onClick={() => {
              setHistory(false);
              filter(setCommitId, "");
            }}
          >
            <IconListDetails size={15} />
            {t("Changes")}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            aria-pressed={history}
            className={VIEW_TAB}
            onClick={() => setHistory(true)}
          >
            <IconHistory size={15} />
            {t("History")}
          </Button>
          {commitId ? (
            <Pill>{t("Commit snapshot · read-only")}</Pill>
          ) : review?.has_uncommitted ? (
            <Pill tone="warn">{t("Uncommitted changes")}</Pill>
          ) : review ? (
            <Pill>{t("Working changes")}</Pill>
          ) : null}
          {review ? (
            <MergedFilter
              count={review.merged_changes}
              pressed={merged}
              onToggle={() => {
                setMerged(!merged);
                setOffset(0);
                setSelectedId(undefined);
              }}
            />
          ) : null}
        </div>
        <BranchChangeFilters
          search={search}
          status={state}
          kind={kind}
          onSearch={(value) => filter(setSearch, value)}
          onStatus={(value) => filter(setState, value)}
          onKind={(value) => filter(setKind, value)}
        />
        {run && <BranchRunIssue key={run.id} run={run} />}
        <IconAction
          size="compact"
          label={t("Refresh changes")}
          onClick={refresh}
        >
          <IconRefresh size={16} />
        </IconAction>
      </div>
      {history ? (
        <BranchHistory
          branchId={environment.id}
          selected={commitId}
          onSelect={(id) => filter(setCommitId, id)}
          revision={review?.commit_id ?? ""}
        />
      ) : null}
      {error ? (
        <div className="mx-3 my-2 shrink-0">
          <ErrorNote
            action={<RetryButton label={t("Retry")} onClick={refresh} />}
          >
            {error}
          </ErrorNote>
        </div>
      ) : null}
      {run && run.status !== "failed" ? (
        <RunProgress
          run={run}
          onCancel={canManage && !busy ? cancel : undefined}
        />
      ) : null}
      {pollError ? (
        <div className="mx-3 my-2 shrink-0">
          <ErrorNote
            action={
              <RetryButton label={t("Retry progress")} onClick={retryPoll} />
            }
          >
            {pollError}
          </ErrorNote>
        </div>
      ) : null}
      {run?.action === "merge" && run.verification ? (
        <MergeVerificationBanner verification={run.verification} />
      ) : null}
      {identityResolutionFailed || resolutionRebase.rebase ? (
        <ResolutionRebaseBanner
          rebase={resolutionRebase.rebase}
          error={resolutionRebase.error}
          busy={resolutionRebase.busy || running}
          readOnly={readOnly}
          onRebase={() => void resolutionRebase.start()}
        />
      ) : null}
      {overlapFindings.length > 0 ? (
        <BranchOverlapBanner
          branchName={environment.name}
          findings={overlapFindings}
          busy={busy || running}
          readOnly={readOnly}
          onReconcile={onReconcile}
        />
      ) : null}
      {review?.merge_leftovers ? (
        <MergeLeftoversBanner
          leftovers={review.merge_leftovers}
          run={run}
          busy={busy}
          onRecover={() => void recoverLeftovers()}
        />
      ) : null}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {loading ? (
          <SkeletonRows label={t("Loading changes…")} count={6} />
        ) : (
          !error &&
          review?.changes.map((change) => (
            <BranchChangeRow
              key={change.id}
              change={change}
              expanded={selectedId === change.id}
              readOnly={readOnly}
              disabled={disabled}
              onToggle={() =>
                setSelectedId(selectedId === change.id ? undefined : change.id)
              }
              onShowSurvivor={showSurvivor}
              onStage={() =>
                void mutate(() =>
                  branchApi.stage(environment.id, change.id, !change.staged),
                )
              }
            />
          ))
        )}
        {!loading && !error && !review?.changes.length ? (
          <EmptyState
            variant="page"
            density="compact"
            icon={IconListDetails}
            title={t("No changes match this view.")}
          />
        ) : null}
      </div>
      <BranchReviewFooter
        branchId={environment.id}
        review={review}
        offset={offset}
        loading={loading}
        error={error}
        readOnly={readOnly}
        disabled={disabled}
        canDelete={canDelete}
        deleteDisabled={deleteDisabled}
        selected={selected}
        message={message}
        onMessageChange={setMessage}
        onOffsetChange={(nextOffset) => {
          setOffset(nextOffset);
          setSelectedId(undefined);
        }}
        onStartRun={(action) => startRun(action)}
        onRecover={(action, reason, selection) =>
          start(action, reason, selection)
        }
      />
    </div>
  );
}

function RetryButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button size="sm" variant="ghost" onClick={onClick}>
      <IconRefresh size={14} />
      {label}
    </Button>
  );
}

const VIEW_TAB =
  "h-7 text-muted-foreground aria-pressed:bg-surface-active aria-pressed:text-primary";
