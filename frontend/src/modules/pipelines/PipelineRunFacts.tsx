import type { ManagedPipelineRunRead } from "./api";
import { useI18n } from "@/lib/i18n";

/** "v22", flagged when the run used an older version than the current one. */
export function RunVersionLabel({
  run,
  activeVersion,
}: {
  run: ManagedPipelineRunRead;
  activeVersion: number;
}) {
  const { t: i18nT } = useI18n();
  const outdated = run.definition_version < activeVersion;
  return (
    <span
      className={outdated ? "text-amber-700 dark:text-amber-300" : undefined}
    >
      {outdated
        ? i18nT("v{value0} (now v{value1})", {
            value0: run.definition_version,
            value1: activeVersion,
          })
        : i18nT("v{value0}", { value0: run.definition_version })}
    </span>
  );
}
