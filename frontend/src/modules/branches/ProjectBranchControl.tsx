import {
  IconCheck,
  IconChevronDown,
  IconGitBranch,
  IconGitPullRequest,
  IconLoader2,
  IconWorld,
} from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

import { useProjectBranch } from "./ProjectBranchContext";
import {
  branchLiveLabel,
  formatChangeSummary,
  formatRelativeActivity,
} from "./branchCollabSummary";
import { useI18n } from "@/lib/i18n";

export function ProjectBranchControl() {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const {
    projectId,
    canManage,
    environments,
    activeEnvironment,
    isBranch,
    loading,
    enterBranch,
    exitBranch,
  } = useProjectBranch();

  if (!projectId || !canManage) return null;

  const selectBranch = async (environmentId?: string) => {
    try {
      await enterBranch(environmentId);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Failed to open branch"),
      );
    }
  };

  const selectMain = async () => {
    try {
      await exitBranch();
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Failed to open Main"),
      );
    }
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-tour="branch-control"
          className={cn(
            "inline-flex h-7 max-w-52 items-center gap-1.5 rounded-sm border px-2 text-xs font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring max-[560px]:w-7 max-[560px]:justify-center max-[560px]:px-0",
            isBranch
              ? "border-amber-500/60 bg-amber-500/15 text-amber-950 hover:bg-amber-500/25 dark:text-amber-100"
              : "border-border bg-background text-foreground hover:bg-surface-hover",
          )}
          aria-label={
            isBranch
              ? i18nT("Project branch: {value0}", {
                  value0: activeEnvironment?.name,
                })
              : i18nT("Main project")
          }
          disabled={loading}
        >
          {isBranch ? <IconGitBranch size={14} /> : <IconWorld size={14} />}
          <span className="truncate max-[560px]:hidden">
            {isBranch ? activeEnvironment?.name : i18nT("Main")}
          </span>
          <IconChevronDown
            size={12}
            className="shrink-0 opacity-70 max-[560px]:hidden"
          />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="text-xs">
          {i18nT("Project version")}
        </DropdownMenuLabel>
        <DropdownMenuItem onSelect={() => void selectMain()}>
          <IconWorld />
          <span className="flex-1">{i18nT("Main")}</span>
          {!isBranch ? <IconCheck /> : null}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        {environments.map((environment) => {
          const live = branchLiveLabel(environment);
          const meta = [
            environment.created_by_name,
            formatRelativeActivity(
              environment.last_activity_at ?? environment.updated_at,
            ),
            environment.total_changes
              ? formatChangeSummary(
                  environment.change_counts,
                  environment.total_changes,
                )
              : null,
          ]
            .filter(Boolean)
            .join(" · ");
          return (
            <DropdownMenuItem
              key={environment.id}
              className="flex flex-col items-start gap-0.5 py-1.5"
              onSelect={() => void selectBranch(environment.id)}
            >
              <div className="flex w-full min-w-0 items-center gap-1.5">
                {live ? (
                  <IconLoader2
                    size={14}
                    aria-hidden
                    className="shrink-0 animate-spin text-primary"
                  />
                ) : (
                  <IconGitBranch size={14} aria-hidden className="shrink-0" />
                )}
                <span className="min-w-0 flex-1 truncate font-medium">
                  {environment.name}
                </span>
                <span className="shrink-0 text-caption capitalize text-muted-foreground">
                  {live ? i18nT(live) : environment.status}
                </span>
                {activeEnvironment?.id === environment.id ? (
                  <IconCheck size={14} className="shrink-0" />
                ) : null}
              </div>
              {meta ? (
                <span className="w-full truncate pl-5 text-caption text-muted-foreground">
                  {meta}
                </span>
              ) : null}
            </DropdownMenuItem>
          );
        })}
        {!environments.length ? (
          <DropdownMenuItem onSelect={() => void selectBranch()}>
            <IconGitBranch />
            {i18nT("Create branch")}
          </DropdownMenuItem>
        ) : null}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={() => navigate(`/projects/${projectId}/branches`)}
        >
          <IconGitPullRequest />
          {i18nT("Review branches")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
