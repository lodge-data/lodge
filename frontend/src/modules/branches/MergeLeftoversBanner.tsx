import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { MergeLeftovers, ProjectBranchRun } from "./api";
import { useProjectBranch } from "./ProjectBranchContext";
import { RUNNING } from "./pollBranchRun";

/**
 * What a merge left out of Main, and the way to get it back as a branch.
 *
 * Recovery runs in the background: ``run`` is the branch's latest run, whose
 * progress the Changes pane already shows. When it is a recovery, the banner
 * reports what it could not bring back.
 */
export function MergeLeftoversBanner({
  leftovers,
  run,
  busy,
  onRecover,
}: {
  leftovers: MergeLeftovers;
  run: ProjectBranchRun | undefined;
  busy: boolean;
  onRecover: () => void;
}) {
  const { t } = useI18n();
  const { canManage, enterBranch } = useProjectBranch();
  const recovery = run?.action === "recover_leftovers" ? run : undefined;
  const recovering = busy || Boolean(recovery && RUNNING.has(recovery.status));
  const unrecoverable =
    recovery?.status === "succeeded"
      ? Number(recovery.report.unrecoverable_changes ?? 0)
      : 0;
  const unrecoverableExamples = Array.isArray(
    recovery?.report.unrecoverable_examples,
  )
    ? (recovery.report.unrecoverable_examples as string[])
    : [];
  const recoveredId = leftovers.recovered_branch_id;
  const hasLeftovers = Boolean(leftovers.changes || recoveredId);
  if (!hasLeftovers && !unrecoverable) return null;
  return (
    <div
      role="alert"
      className="shrink-0 border-b bg-amber-500/12 px-3 py-1.5 text-caption"
    >
      {hasLeftovers ? (
        <p>
          <span className="font-medium">
            {t("{value0} changes were not merged", {
              value0: leftovers.changes,
            })}
          </span>{" "}
          <span className="text-muted-foreground">
            {recoveredId
              ? t("They were recovered as a branch to commit and merge.")
              : t(
                  "They were not committed when this branch merged, so they are not in Main. Nothing was deleted.",
                )}
          </span>
        </p>
      ) : null}
      {leftovers.examples.length ? (
        <p className="break-words text-muted-foreground">
          {leftovers.examples.join(", ")}
          {leftovers.changes > leftovers.examples.length
            ? t(" and {value0} more", {
                value0: leftovers.changes - leftovers.examples.length,
              })
            : null}
        </p>
      ) : null}
      {unrecoverable ? (
        <p className="break-words">
          {t(
            "{value0} changes could not be recovered: their content no longer exists. They were set aside, not deleted.",
            { value0: unrecoverable },
          )}
          {unrecoverableExamples.length ? (
            <span className="text-muted-foreground">
              {" "}
              {unrecoverableExamples.join(", ")}
              {unrecoverable > unrecoverableExamples.length
                ? t(" and {value0} more", {
                    value0: unrecoverable - unrecoverableExamples.length,
                  })
                : null}
            </span>
          ) : null}
        </p>
      ) : null}
      <div className="mt-1 flex items-center gap-2">
        {recoveredId ? (
          <Button
            size="sm"
            variant="secondary"
            className="h-7"
            // enterBranch reloads the branch list itself when it does not know the id.
            onClick={() => void enterBranch(recoveredId)}
          >
            {t("Open recovered branch")}
          </Button>
        ) : canManage && leftovers.changes ? (
          <Button
            size="sm"
            variant="secondary"
            className="h-7"
            disabled={recovering}
            onClick={onRecover}
          >
            {recovering ? t("Recovering…") : t("Recover as a branch")}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
