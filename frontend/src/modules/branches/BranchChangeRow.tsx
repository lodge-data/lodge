import { IconMinus, IconPlus } from "@tabler/icons-react";
import { IconAction } from "@/components/ui/icon-action";
import { Pill } from "@/components/ui/pill";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { ChangeInspector } from "./BranchReviewDetails";
import {
  isMergedAway,
  mergeSummary,
  readableChangeName,
  readableKind,
  type ShowSurvivor,
} from "./branchReviewText";
import { CHANGE_STATE_TONES, changeKindVisual } from "./branchVisuals";
import type { ProjectBranchChange } from "./api";

export function BranchChangeRow({
  change,
  expanded,
  readOnly,
  disabled,
  onToggle,
  onStage,
  onShowSurvivor,
}: {
  change: ProjectBranchChange;
  expanded: boolean;
  readOnly: boolean;
  disabled: boolean;
  onToggle: () => void;
  onStage: () => void;
  onShowSurvivor: ShowSurvivor;
}) {
  const { t } = useI18n();
  const kind = changeKindVisual(change.resource_kind);
  const displayName = readableChangeName(
    change.resource_kind,
    change.display_name,
  );
  const verb = change.staged ? t("Unstage") : t("Stage");
  const merge = mergeSummary(t, change.merge);
  const archivedOnBranch = change.details?.lifecycle_action === "archive";
  const pendingWritebacks = change.source_writebacks?.length ?? 0;
  return (
    <>
      <div
        className={cn(
          "group/row flex min-w-0 items-center gap-3 border-b border-border/60 pl-3 pr-2 transition-colors",
          expanded ? "bg-surface-selected" : "hover:bg-surface-hover",
        )}
      >
        <span
          className={cn(
            "grid size-7 shrink-0 place-items-center rounded-full",
            kind.discClass,
          )}
        >
          <kind.Icon size={15} aria-hidden />
        </span>
        <button
          type="button"
          aria-label={t("Inspect {value0}", {
            value0: displayName,
          })}
          aria-expanded={expanded}
          className="min-w-0 flex-1 py-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          onClick={onToggle}
        >
          <span className="block truncate text-body font-medium">
            {displayName}
          </span>
          <span className="block truncate text-caption text-muted-foreground">
            {readableKind(change.resource_kind)}
            {archivedOnBranch ? ` · ${t("Archived on branch")}` : ""}
            {pendingWritebacks === 1
              ? ` · ${t("1 source update on merge")}`
              : pendingWritebacks > 1
                ? ` · ${t("{count} source updates on merge", { count: pendingWritebacks })}`
                : ""}
            {change.summary ? ` · ${change.summary}` : ""}
            {merge ? ` · ${merge}` : ""}
          </span>
        </button>
        {isMergedAway(change.merge) ? <Pill>{t("Merged")}</Pill> : null}
        <Pill tone={CHANGE_STATE_TONES[change.state]}>
          {readableKind(change.state)}
        </Pill>
        {!readOnly && change.state !== "committed" ? (
          <IconAction
            rowAction
            label={t("{value0} {value1}", {
              value0: verb,
              value1: displayName,
            })}
            tooltip={verb}
            disabled={disabled}
            onClick={onStage}
          >
            {change.staged ? <IconMinus size={18} /> : <IconPlus size={18} />}
          </IconAction>
        ) : !readOnly ? (
          <span className="size-8 shrink-0" aria-hidden />
        ) : null}
      </div>
      {expanded && (
        <ChangeInspector
          change={change}
          onClose={onToggle}
          onShowSurvivor={onShowSurvivor}
        />
      )}
    </>
  );
}
