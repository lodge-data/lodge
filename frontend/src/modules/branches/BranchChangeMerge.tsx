import { Button } from "@/components/ui/button";
import { ToggleChip } from "@/components/ui/chip";
import { useI18n } from "@/lib/i18n";
import type { BranchChangeMerge } from "./api";
import { isMergedAway, type ShowSurvivor } from "./branchReviewText";

/** Inspector rows for a change's merge; the survivor opens when it is on the branch. */
export function MergeFacts({
  merge,
  onShowSurvivor,
}: {
  merge: BranchChangeMerge | null | undefined;
  onShowSurvivor?: ShowSurvivor;
}) {
  const { t } = useI18n();
  if (!merge) return null;
  if (isMergedAway(merge)) {
    const survivor = merge.merged_into;
    const changeId = survivor?.change_id;
    return (
      <>
        <dt className="text-muted-foreground">{t("Merged into")}</dt>
        <dd className="min-w-0 break-words">
          {!survivor ? (
            t("A record you cannot open")
          ) : changeId && onShowSurvivor ? (
            <Button
              variant="link"
              className="h-auto p-0 text-left text-label underline decoration-dotted underline-offset-2"
              onClick={() => onShowSurvivor(changeId, survivor.display_name)}
            >
              {survivor.display_name}
            </Button>
          ) : (
            survivor.display_name
          )}
        </dd>
      </>
    );
  }
  if (!merge.absorbed_count) return null;
  return (
    <>
      <dt className="text-muted-foreground">{t("Absorbed")}</dt>
      <dd>
        {merge.absorbed_count === 1
          ? t("1 record merged into this one")
          : t("{value0} records merged into this one", {
              value0: merge.absorbed_count,
            })}
      </dd>
    </>
  );
}

/**
 * The whole view's merge count as a filter toggle. Shown while there are
 * merges, while the filter is on, and when the count timed out (so the filter
 * stays reachable).
 */
export function MergedFilter({
  count,
  pressed,
  onToggle,
}: {
  count: number | null | undefined;
  pressed: boolean;
  onToggle: () => void;
}) {
  const { t } = useI18n();
  if (!count && count !== null && !pressed) return null;
  return (
    <span className="shrink-0 whitespace-nowrap">
      <ToggleChip density="compact" pressed={pressed} onToggle={onToggle}>
        {count === null
          ? t("Merged · count unavailable")
          : count === 1
            ? t("1 record merged")
            : t("{value0} records merged", { value0: count ?? 0 })}
      </ToggleChip>
    </span>
  );
}
