import { getActiveLocale, useI18n } from "@/lib/i18n";
import { unresolvedTargetSummary } from "./unresolvedTargets";

/** The last run's unresolved relationship references, with the reason for each. */
export function UnresolvedTargetSamples({
  stageStatuses,
}: {
  stageStatuses: Record<string, unknown> | null | undefined;
}) {
  const { t: i18nT } = useI18n();
  const summary = unresolvedTargetSummary(stageStatuses);
  if (!summary) return null;
  return (
    <div data-testid="unresolved-targets" className="space-y-0.5">
      <div className="text-amber-700 dark:text-amber-200">
        {summary.samples.length < summary.count
          ? i18nT(
              "{count} relationship references were not linked. Examples from the last run:",
              { count: summary.count.toLocaleString(getActiveLocale()) },
            )
          : i18nT("{count, plural, one {# relationship reference was not linked} other {# relationship references were not linked}}:", {
              count: summary.count,
            })}
      </div>
      {summary.samples.some((sample) => sample.identity && !sample.reason) && (
        <p>{i18nT("Check the listed values against the records in the selected target mapping. Correct the source value or select the mapping that contains the intended record, then run again.")}</p>
      )}
      <ul className="max-h-64 space-y-0.5 overflow-y-auto pl-3">
        {summary.samples.map((sample, index) => (
          <li key={index} className="break-words">
            <span>{sample.relationshipType.replaceAll("_", " ")}</span>
            {sample.identity ? (
              <span>
                {" "}
                {Object.entries(sample.identity)
                  .map(([key, value]) => `${key.replaceAll("_", " ")}: ${value}`)
                  .join(", ")}
              </span>
            ) : null}
            {sample.reason ? <span>{` - ${sample.reason}`}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
