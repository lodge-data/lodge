import {
  IconCircleCheckFilled,
  IconGitBranch,
  IconLoader2,
} from "@tabler/icons-react";

import { Pill } from "@/components/ui/pill";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

import type { ProjectBranch } from "./api";
import {
  branchLiveLabel,
  formatChangeSummary,
  formatRelativeActivity,
} from "./branchCollabSummary";
import { branchStatusTone } from "./branchVisuals";

export function BranchListItem({
  branch,
  current,
  selected,
  onSelect,
}: {
  branch: ProjectBranch;
  current: boolean;
  selected: boolean;
  onSelect: () => void;
}) {
  const { t } = useI18n();
  const live = branchLiveLabel(branch);
  const activity = formatRelativeActivity(
    branch.last_activity_at ?? branch.updated_at,
  );
  const authorMeta = [branch.created_by_name, activity]
    .filter(Boolean)
    .join(" · ");
  const isActive = branch.status === "active" || branch.status === "merging";
  const scopeSummary = isActive
    ? formatChangeSummary(branch.change_counts, branch.total_changes)
    : null;
  const overlaps = branch.overlapping_branch_names ?? [];

  return (
    <button
      type="button"
      title={branch.name}
      aria-current={selected ? "page" : undefined}
      onClick={onSelect}
      className={cn(
        "group flex w-full min-w-0 flex-col gap-0.5 rounded-lg px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        selected
          ? "bg-surface-selected text-foreground"
          : "text-foreground hover:bg-surface-hover",
      )}
    >
      <div className="flex min-w-0 items-center gap-2">
        {live ? (
          <IconLoader2
            size={15}
            aria-hidden
            className="shrink-0 animate-spin text-primary"
          />
        ) : current ? (
          <IconCircleCheckFilled
            size={15}
            aria-hidden
            className="shrink-0 text-primary"
          />
        ) : (
          <IconGitBranch
            size={15}
            aria-hidden
            className="shrink-0 text-muted-foreground"
          />
        )}
        <span className="min-w-0 flex-1 truncate text-label font-medium">
          {branch.name}
          {current ? <span className="sr-only"> {t("Checked out")}</span> : null}
        </span>
        <Pill
          tone={branchStatusTone(branch.status)}
          className="hidden shrink-0 capitalize @min-[700px]:inline-flex"
        >
          {branch.status}
        </Pill>
      </div>
      {authorMeta ? (
        <div className="truncate pl-[23px] text-caption text-muted-foreground">
          {authorMeta}
        </div>
      ) : null}
      {scopeSummary || live || overlaps.length > 0 ? (
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 pl-[23px] text-caption">
          {live ? (
            <span className="font-medium text-primary">{t(live)}</span>
          ) : null}
          {scopeSummary ? (
            <span className="truncate text-muted-foreground">
              {scopeSummary}
            </span>
          ) : null}
          {overlaps.length > 0 ? (
            <span className="truncate font-medium text-amber-600 dark:text-amber-400">
              {overlaps.length === 1
                ? t("Overlaps {value0}", { value0: overlaps[0] })
                : t("Overlaps {value0} branches", { value0: overlaps.length })}
            </span>
          ) : null}
        </div>
      ) : null}
    </button>
  );
}
