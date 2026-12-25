import { IconGitBranch, IconLoader2 } from "@tabler/icons-react";
import { useInRouterContext, useNavigate } from "react-router-dom";

import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { defineSourceText, useI18n } from "@/lib/i18n";

import { useOptionalProjectBranch } from "./ProjectBranchContext";
import {
  branchesEditingResource,
  branchLiveLabel,
  formatRelativeActivity,
} from "./branchCollabSummary";

interface ActiveBranchesPillProps {
  resourceKind?: string;
  resourceId?: string;
  resourceKinds?: readonly string[];
}

/**
 * Compact in-context header indicator shown when another active branch in this
 * project modifies the resource currently being viewed (app, ontology,
 * automation, document, etc.). Renders nothing when no other branch touches it.
 */
export function ActiveBranchesPill(props: ActiveBranchesPillProps) {
  const inRouter = useInRouterContext();
  const ctx = useOptionalProjectBranch();
  if (!inRouter || !ctx || !ctx.projectId || !ctx.environments.length) {
    return null;
  }
  return <ActiveBranchesPillContent {...props} />;
}

function ActiveBranchesPillContent({
  resourceKind,
  resourceId,
  resourceKinds,
}: ActiveBranchesPillProps) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const ctx = useOptionalProjectBranch();
  if (!ctx || !ctx.projectId || !ctx.environments.length) return null;

  const editing = branchesEditingResource(
    ctx.environments,
    ctx.activeEnvironment?.id ?? null,
    { resourceKind, resourceId, resourceKinds },
  );
  if (!editing.length) return null;

  const label =
    editing.length === 1
      ? t("1 branch editing")
      : t("{value0} branches editing", { value0: editing.length });
  const tooltip =
    editing.length === 1
      ? t("{value0} is editing this in another branch. Click to review.", {
          value0: editing[0].branch.created_by_name || editing[0].branch.name,
        })
      : t("{value0} active branches are editing this. Click to review.", {
          value0: editing.length,
        });

  return (
    <DropdownMenu>
      <ShellTooltip label={defineSourceText(tooltip)}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={label}
            className="inline-flex h-6 shrink-0 items-center gap-1 rounded-sm border border-amber-500/45 bg-amber-500/12 px-1.5 text-caption font-medium text-amber-800 transition-colors hover:bg-amber-500/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:text-amber-300"
          >
            <IconGitBranch size={13} aria-hidden className="shrink-0" />
            <span className="truncate">{label}</span>
          </button>
        </DropdownMenuTrigger>
      </ShellTooltip>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="text-caption font-medium text-muted-foreground">
          {t("Other active branches editing this")}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {editing.map(({ branch, matches }) => {
          const live = branchLiveLabel(branch);
          const activity = formatRelativeActivity(
            branch.last_activity_at ?? branch.updated_at,
          );
          const meta = [branch.created_by_name, activity]
            .filter(Boolean)
            .join(" · ");
          const changeDetail =
            matches.length === 1
              ? matches[0].change_type
              : t("{value0} changes", { value0: matches.length });
          return (
            <DropdownMenuItem
              key={branch.id}
              className="flex flex-col items-start gap-0.5 py-1.5"
              onSelect={() =>
                navigate(
                  `/projects/${ctx.projectId}/branches?branch=${encodeURIComponent(branch.id)}`,
                )
              }
            >
              <div className="flex w-full min-w-0 items-center gap-1.5">
                {live ? (
                  <IconLoader2
                    size={13}
                    aria-hidden
                    className="shrink-0 animate-spin text-primary"
                  />
                ) : (
                  <IconGitBranch
                    size={13}
                    aria-hidden
                    className="shrink-0 text-muted-foreground"
                  />
                )}
                <span className="min-w-0 flex-1 truncate text-label font-medium">
                  {branch.name}
                </span>
                <span className="shrink-0 text-caption capitalize text-muted-foreground">
                  {changeDetail}
                </span>
              </div>
              {meta || live ? (
                <span className="w-full truncate pl-[19px] text-caption text-muted-foreground">
                  {[meta, live ? t(live) : null].filter(Boolean).join(" · ")}
                </span>
              ) : null}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
