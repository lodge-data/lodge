import { useI18n } from "@/lib/i18n";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";

/** The record page for an id the selected branch (or Main) does not hold. */
export function EntityNotOnBranch() {
  const { t: i18nT } = useI18n();
  const { activeEnvironment } = useProjectBranch();
  return (
    <div
      className="text-muted-foreground flex h-full items-center justify-center text-sm"
      role="status"
    >
      {i18nT("This record isn't on {value0}", {
        value0: activeEnvironment?.name ?? i18nT("Main"),
      })}
    </div>
  );
}
