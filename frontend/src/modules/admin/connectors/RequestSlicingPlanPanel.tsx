import { useMemo } from "react";
import type { SchemaFormValue } from "@/api/types";
import {
  requestSlicingFieldTitle,
  requestSlicingSummaries,
  selectedRequestSlicingStreams,
  type RequestSlicingFeature,
} from "./connectorFeatures";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function RequestSlicingPlanPanel({
  feature,
  value,
}: {
  feature: RequestSlicingFeature;
  value: SchemaFormValue;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const summaries = useMemo(
    () => requestSlicingSummaries(value, feature),
    [feature, value],
  );
  const selectedStreams = selectedRequestSlicingStreams(value, feature);
  const knownRequestCount = summaries.every(
    (summary) => summary.configuredRequestCount !== null,
  )
    ? summaries.reduce(
        (total, summary) => total + (summary.configuredRequestCount ?? 0),
        0,
      )
    : null;
  const missingStreamCount = summaries.filter(
    (summary) => summary.missingRequirements.length > 0,
  ).length;
  const requestSlicesLabel =
    missingStreamCount > 0
      ? defineSourceText("Needs input")
      : knownRequestCount === null
        ? defineSourceText("Discovery dependent")
        : String(knownRequestCount);
  const autoFields = Array.from(
    new Set(
      summaries.flatMap((summary) =>
        summary.autoDiscoveredFields.map((field) =>
          requestSlicingFieldTitle(feature, field),
        ),
      ),
    ),
  );
  const visibleSummaries = summaries.slice(0, 6);

  return (
    <div className="rounded-lg border border-border bg-surface-raised p-3 text-label">
      <div className="flex items-center justify-between gap-3">
        <div className="font-semibold text-foreground">
          {i18nT("Sync plan")}
        </div>
        <div className="text-caption uppercase tracking-wide text-muted-foreground">
          {i18nT("{count, plural, one {# stream} other {# streams}}", {
            count: selectedStreams.length,
          })}
        </div>
      </div>
      <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div>
          <div className="text-caption text-muted-foreground">
            {i18nT("Request slices")}
          </div>
          <div className="mt-0.5 text-foreground">{requestSlicesLabel}</div>
        </div>
        <div>
          <div className="text-caption text-muted-foreground">
            {i18nT("Auto-discovered")}
          </div>
          <div className="mt-0.5 text-foreground">
            {autoFields.length > 0 ? autoFields.join(", ") : i18nT("None")}
          </div>
        </div>
      </div>
      {missingStreamCount > 0 && (
        <div className="mt-2 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-amber-800 dark:text-amber-200">
          {i18nT(
            "{count, plural, one {# selected stream needs more filter or partition values.} other {# selected streams need more filter or partition values.}}",
            {
              count: missingStreamCount,
            },
          )}
        </div>
      )}
      {visibleSummaries.length > 0 && (
        <ul className="mt-2 space-y-1">
          {visibleSummaries.map((summary) => (
            <li
              key={summary.key}
              className="rounded border border-border bg-background px-2 py-1"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate font-mono">
                  {summary.key}
                </span>
                <span className="shrink-0 text-caption text-muted-foreground">
                  {summary.missingRequirements.length > 0
                    ? i18nT("needs input")
                    : summary.configuredRequestCount === null
                      ? i18nT("auto")
                      : i18nT("{value0} req", {
                          value0: summary.configuredRequestCount,
                        })}
                </span>
              </div>
              {summary.missingRequirements.length > 0 && (
                <div className="mt-0.5 text-caption text-amber-700 dark:text-amber-200">
                  {i18nRich("Needs {value0}", {
                    value0: summary.missingRequirements.join(", "),
                  })}
                </div>
              )}
            </li>
          ))}
          {summaries.length > visibleSummaries.length && (
            <li className="text-caption text-muted-foreground">
              {i18nRich("{value0} more streams selected.", {
                value0: summaries.length - visibleSummaries.length,
              })}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
