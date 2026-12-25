import { useMemo } from "react";

import { useI18n } from "@/lib/i18n";
import {
  isAgentOutputReview,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import {
  citationChecks,
  citationStatusLabel,
  type CitationCheckSummary,
} from "@/modules/approvals/citationVerification";
import {
  reportedParameterNames,
  type ReviewField,
} from "@/modules/approvals/operationReview";

/** What a reviewer should know about where a pending run's values came from:
 * for an agent's held output, which values it reported; and, when the run
 * recorded quote checks, whether each citation was found where it points. */
export function ReviewEvidenceNotes({
  run,
  fields,
}: {
  run: OperationRunSummary;
  fields: ReviewField[];
}) {
  const { t: i18nT } = useI18n();
  const citations = useMemo(() => citationChecks(run), [run]);
  const reportedLabels = useMemo(() => {
    const reported = reportedParameterNames(run);
    return fields
      .filter(
        (field) => field.scope === "parameter" && reported.has(field.name),
      )
      .map((field) => field.label);
  }, [fields, run]);
  return (
    <>
      {run.parameters_withheld || run.policy_decision_withheld || run.result_withheld ? (
        <p role="status" className="text-caption leading-snug text-muted-foreground">
          {i18nT("Some action details are withheld.")}
        </p>
      ) : null}
      {isAgentOutputReview(run) && !run.parameters_withheld ? (
        <p className="text-caption leading-snug text-muted-foreground">
          {reportedLabels.length > 0
            ? i18nT(
                "The agent reported {value0}. Nothing is written until you approve.",
                { value0: reportedLabels.join(", ") },
              )
            : i18nT(
                "The agent reported these values. Nothing is written until you approve.",
              )}
        </p>
      ) : null}
      {citations ? <CitationChecks summary={citations} /> : null}
    </>
  );
}

/** Per-citation quote checks on a pending run: a count, then one row per
 * cited item. Informational only; it never blocks a decision. */
function CitationChecks({ summary }: { summary: CitationCheckSummary }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded-md border border-border/60 bg-muted/20 px-2.5 py-1.5">
      <div className="text-caption font-medium text-foreground">
        {summary.problems > 0
          ? i18nT("Citations: {verified} verified, {problems} need a look", {
              verified: summary.verified,
              problems: summary.problems,
            })
          : i18nT("Citations: all {count} verified", {
              count: summary.verified,
            })}
      </div>
      <ul className="mt-1 max-h-32 space-y-0.5 overflow-y-auto">
        {summary.checks.map((check) => (
          <li
            key={check.key}
            className="flex min-w-0 items-center gap-1.5 text-caption"
          >
            <span
              className={
                check.status === "verified"
                  ? "shrink-0 rounded border border-emerald-500/40 px-1 text-caption text-emerald-600 dark:text-emerald-400"
                  : "shrink-0 rounded border border-amber-500/50 px-1 text-caption text-amber-700 dark:text-amber-300"
              }
            >
              {i18nT(citationStatusLabel(check.status))}
            </span>
            <span
              className="min-w-0 truncate text-muted-foreground"
              title={check.snippetFull ?? undefined}
            >
              {check.item.map((part) => i18nT(part)).join(" · ")}
              {check.snippet
                ? i18nT(" · “{snippet}”", { snippet: check.snippet })
                : ""}
              {check.locator ? ` · ${check.locator}` : ""}
              {check.status !== "verified" && check.foundOnPages.length
                ? i18nT(" · found on p. {pages}", {
                    pages: check.foundOnPages.join(", "),
                  })
                : ""}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
