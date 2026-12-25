import { IconAlertTriangle, IconChevronRight } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { ProjectBranchReviewCheck } from "./api";
import { BranchOverlapItems } from "./BranchOverlapItems";
import {
  blockingOverlapChecks,
  buildReconcilePrompt,
} from "./branchReconcilePrompt";

/**
 * Single-line collapsible banner shown on branch review when deterministic
 * checks detect overlapping types/operations with Main or scratch records,
 * expanding into a full-width structured comparison view.
 */
export function BranchOverlapBanner({
  branchName,
  findings,
  busy,
  readOnly,
  onReconcile,
}: {
  branchName: string;
  findings: ProjectBranchReviewCheck[];
  busy: boolean;
  readOnly: boolean;
  onReconcile?: (prompt: string) => void;
}) {
  const { t } = useI18n();
  if (!findings.length) return null;
  const blocking = blockingOverlapChecks(findings).length > 0;
  const examples = findings.flatMap((item) => item.examples ?? []).slice(0, 6);
  const explanation = blocking
    ? t(
        "Reconcile on the branch to reuse Main's existing links and actions, or confirm Merge anyway.",
      )
    : findings[0].detail;
  const compactHeadline = blocking
    ? examples.length > 0
      ? t("{value0} overlaps with Main", { value0: examples.length })
      : t("Overlaps Main")
    : findings[0].detail;

  return (
    <div
      role="alert"
      className="shrink-0 border-b bg-surface-raised px-3 py-1.5 text-caption"
    >
      <details className="group min-w-0">
        <summary className="flex min-h-6 cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden">
          <IconChevronRight
            size={14}
            aria-hidden
            className="shrink-0 text-amber-600 transition-transform group-open:rotate-90 dark:text-amber-400"
          />
          <IconAlertTriangle
            size={15}
            aria-hidden
            className="shrink-0 text-amber-600 dark:text-amber-400"
          />
          <span className="truncate font-medium text-foreground">
            {compactHeadline}
          </span>
          {blocking ? (
            <span className="hidden min-w-0 flex-1 truncate text-muted-foreground @min-[640px]:inline">
              — {t("reconcile on branch or merge anyway")}
            </span>
          ) : (
            <span className="flex-1" />
          )}
          {examples.length > 0 ? (
            <span className="shrink-0 text-muted-foreground underline decoration-dotted underline-offset-2 group-open:hidden">
              {t("View")}
            </span>
          ) : null}
          {!readOnly && onReconcile ? (
            <Button
              size="sm"
              variant="outline"
              className="h-6 shrink-0"
              disabled={busy}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                onReconcile(buildReconcilePrompt(branchName, findings));
              }}
            >
              {t("Reconcile on branch")}
            </Button>
          ) : null}
        </summary>
        <div className="mt-2 space-y-1.5 pb-1">
          <p className="text-caption text-muted-foreground">{explanation}</p>
          <BranchOverlapItems examples={examples} />
        </div>
      </details>
    </div>
  );
}
