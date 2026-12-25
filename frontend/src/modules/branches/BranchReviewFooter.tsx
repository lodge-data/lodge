import {
  IconAlertTriangle,
  IconChevronDown,
  IconChevronLeft,
  IconChevronRight,
  IconChevronUp,
  IconCircleCheck,
  IconCircleX,
  IconGitCommit,
  IconGitMerge,
  IconMinus,
  IconPlus,
  IconTrash,
} from "@tabler/icons-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type {
  ProjectBranchChange,
  ProjectBranchReview,
  ProjectBranchRun,
} from "./api";
import { BranchRecoveryChanges } from "./BranchRecoveryChanges";
import { ReviewChecks, ReviewRangeSummary } from "./BranchReviewDetails";
import { PILL_FIELD } from "./branchVisuals";
import type { RebaseResolution } from "./revertSelection";

const DANGER =
  "text-destructive hover:bg-destructive/10 hover:text-destructive";

function summarizeChecks(checks: ProjectBranchReview["checks"]) {
  let failed = 0;
  let warnings = 0;
  let passed = 0;
  for (const check of checks) {
    if (check.status === "failed") failed += 1;
    else if (check.informational && check.reconcilable) warnings += 1;
    else passed += 1;
  }
  return { failed, warnings, passed };
}

/**
 * Compact status strip (pagination + collapsible check summary) and
 * stage/commit/merge footer for branch review. Keeps vertical chrome minimal
 * so the changes list gets the screen.
 */
export function BranchReviewFooter({
  branchId,
  review,
  offset,
  loading,
  error,
  readOnly,
  disabled,
  canDelete,
  deleteDisabled,
  selected,
  message,
  onMessageChange,
  onOffsetChange,
  onStartRun,
  onRecover,
}: {
  branchId: string;
  review: ProjectBranchReview | undefined;
  offset: number;
  loading: boolean;
  error: string | undefined;
  readOnly: boolean;
  disabled: boolean;
  canDelete: boolean;
  deleteDisabled: boolean;
  selected: ProjectBranchChange | undefined;
  message: string;
  onMessageChange: (value: string) => void;
  onOffsetChange: (nextOffset: number) => void;
  onStartRun: (action: ProjectBranchRun["action"]) => Promise<void> | void;
  onRecover: (
    action: "rebase" | "revert",
    reason: string,
    selection: {
      change_ids: string[];
      expected_commit_id: string;
      resolutions?: Record<string, RebaseResolution>;
    },
  ) => Promise<void>;
}) {
  const { t } = useI18n();
  const [checksOpen, setChecksOpen] = useState(false);
  const checks = review?.checks ?? [];
  const counts = summarizeChecks(checks);
  const deferredNote =
    review?.checks_deferred && !readOnly
      ? t("Checks run when you choose Check & merge.")
      : null;

  const CheckIcon =
    counts.failed > 0
      ? IconCircleX
      : counts.warnings > 0
        ? IconAlertTriangle
        : IconCircleCheck;
  const checkTone =
    counts.failed > 0
      ? "text-destructive"
      : counts.warnings > 0
        ? "text-amber-700 dark:text-amber-400"
        : "text-emerald-600 dark:text-emerald-400";
  const checkParts: string[] = [];
  if (counts.failed > 0)
    checkParts.push(
      counts.failed === 1
        ? t("1 check failed")
        : t("{value0} checks failed", { value0: counts.failed }),
    );
  if (counts.warnings > 0)
    checkParts.push(
      counts.warnings === 1
        ? t("1 warning")
        : t("{value0} warnings", { value0: counts.warnings }),
    );
  if (counts.passed > 0)
    checkParts.push(
      checkParts.length > 0
        ? t("{value0} passed", { value0: counts.passed })
        : counts.passed === 1
          ? t("1 check passed")
          : t("{value0} checks passed", { value0: counts.passed }),
    );

  return (
    <>
      {checksOpen && checks.length > 0 ? (
        <ReviewChecks checks={checks} deferredNote={deferredNote} />
      ) : null}
      <div className="flex min-h-8 shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-t px-3 py-1 text-caption">
        <div className="flex min-w-0 items-center gap-1">
          {review && !loading ? (
            <ReviewRangeSummary review={review} offset={offset} />
          ) : null}
          <IconAction
            size="compact"
            label={t("Previous")}
            disabled={!offset || loading}
            onClick={() => onOffsetChange(Math.max(0, offset - 100))}
          >
            <IconChevronLeft size={16} />
          </IconAction>
          <IconAction
            size="compact"
            label={t("Next")}
            disabled={!review?.has_more || loading || Boolean(error)}
            onClick={() => onOffsetChange(offset + 100)}
          >
            <IconChevronRight size={16} />
          </IconAction>
        </div>
        <span className="flex-1" />
        {checks.length > 0 ? (
          <button
            type="button"
            aria-expanded={checksOpen}
            onClick={() => setChecksOpen((open) => !open)}
            className="inline-flex h-6 items-center gap-1.5 rounded-md px-1.5 text-caption transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <CheckIcon size={14} aria-hidden className={cn("shrink-0", checkTone)} />
            <span className={counts.failed > 0 ? "font-medium text-destructive" : "text-muted-foreground"}>
              {checkParts.join(" · ")}
            </span>
            {checksOpen ? (
              <IconChevronDown size={14} aria-hidden className="text-muted-foreground" />
            ) : (
              <IconChevronUp size={14} aria-hidden className="text-muted-foreground" />
            )}
          </button>
        ) : deferredNote ? (
          <span className="truncate text-muted-foreground">{deferredNote}</span>
        ) : null}
        {readOnly && canDelete ? (
          <Button
            size="sm"
            variant="ghost"
            className={cn(DANGER, "h-7")}
            disabled={deleteDisabled}
            onClick={() => onStartRun("delete")}
          >
            <IconTrash size={15} />
            {t("Delete")}
          </Button>
        ) : null}
      </div>
      {review &&
      !readOnly &&
      (review.has_staged === null || review.has_uncommitted === null) ? (
        <p
          role="status"
          className="shrink-0 border-t px-3 py-1 text-caption text-muted-foreground"
        >
          {t(
            "Change status is not yet available. Actions will check before proceeding.",
          )}
        </p>
      ) : null}
      {!readOnly ? (
        <div className="shrink-0 space-y-1.5 border-t bg-surface-sunken px-3 py-1.5">
          <div className="flex flex-wrap items-center gap-1">
            <Button
              size="sm"
              variant="outline"
              className="h-7"
              disabled={disabled || !review || review.has_uncommitted === false}
              onClick={() => onStartRun("stage")}
            >
              <IconPlus size={15} />
              {t("Add all")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className="h-7"
              disabled={disabled || !review || review.has_staged === false}
              onClick={() => onStartRun("unstage")}
            >
              <IconMinus size={15} />
              {t("Unstage all")}
            </Button>
            <span className="flex-1" />
            {review?.latest_commit ? (
              <BranchRecoveryChanges
                key={`resolve:${branchId}:${review.latest_commit.id}`}
                rebase
                disabled={disabled}
                commitId={review.latest_commit.id}
                selected={
                  selected?.state === "committed" ? selected : undefined
                }
                onRecover={(reason, selection) =>
                  onRecover("rebase", reason, selection)
                }
              />
            ) : null}
            {review?.latest_commit ? (
              <BranchRecoveryChanges
                key={`${branchId}:${review.latest_commit.id}`}
                disabled={disabled}
                commitId={review.latest_commit.id}
                selected={
                  selected?.state === "committed" ? selected : undefined
                }
                onRecover={(reason, selection) =>
                  onRecover("revert", reason, selection)
                }
              />
            ) : null}
            <Button
              size="sm"
              variant="ghost"
              className={cn(DANGER, "h-7")}
              disabled={disabled}
              onClick={() => onStartRun("delete")}
            >
              <IconTrash size={15} />
              {t("Delete")}
            </Button>
          </div>
          <div className="grid grid-cols-2 gap-1.5 @min-[600px]:grid-cols-[minmax(0,1fr)_auto_auto]">
            <Input
              aria-label={t("Commit message")}
              placeholder={t("Commit message")}
              className={cn(
                PILL_FIELD,
                "col-span-2 h-8 bg-background px-4 shadow-none @min-[600px]:col-span-1",
              )}
              value={message}
              onChange={(event) => onMessageChange(event.target.value)}
              disabled={disabled}
            />
            <Button
              size="sm"
              variant="outline"
              className="h-8"
              disabled={
                disabled ||
                !review ||
                review.has_staged === false ||
                !message.trim()
              }
              onClick={() => onStartRun("commit")}
            >
              <IconGitCommit size={15} />
              {t("Commit")}
            </Button>
            <Button
              size="sm"
              className="h-8"
              disabled={disabled || !review?.commit_id}
              onClick={() => onStartRun("merge")}
            >
              <IconGitMerge size={15} />
              {t("Check & merge")}
            </Button>
          </div>
        </div>
      ) : null}
    </>
  );
}
