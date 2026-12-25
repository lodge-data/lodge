import { GroupLabel } from "@/components/ui/group-label";
import { useI18n } from "@/lib/i18n";

import type { AppTemplateUpdateResult } from "./api";
import { needsFitKindLabel } from "./installReport";
import { MissingList, ROW_LIST as LIST } from "./MissingList";

/** What an applied update did, and what it left for the installer. */
export function UpdateReportView({
  result,
}: {
  result: AppTemplateUpdateResult;
}) {
  const { t: i18nT } = useI18n();
  const fileCount = Object.keys(result.files).length;
  const applied = result.type_changes.filter((c) => c.action === "apply");
  const left = [...result.needs_fit, ...result.review];
  const typeReviews = result.type_changes.filter((c) => c.action === "review");
  return (
    <div
      className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto"
      data-testid="update-report"
    >
      <section className="flex flex-col gap-1.5">
        <GroupLabel className="px-0">{i18nT("Updated")}</GroupLabel>
        <ul className="flex flex-col gap-0.5 text-body">
          <li>
            {fileCount === 1
              ? i18nT("1 app file")
              : i18nT("{value0} app files", { value0: fileCount })}
          </li>
          {applied.map((change, index) => (
            <li key={`type:${index}`} className="break-words">
              {change.summary}
            </li>
          ))}
          {result.installed.map((item) => (
            <li
              key={`installed:${item.kind}:${item.name}`}
              className="break-words"
            >
              {i18nT("{value0} {value1} added", {
                value0: i18nT(needsFitKindLabel(item.kind)),
                value1: item.name,
              })}
            </li>
          ))}
          {result.updated.map((name) => (
            <li key={`updated:${name}`} className="break-words">
              {i18nT("Updated action {value0}", { value0: name })}
            </li>
          ))}
          {result.kept.map((name) => (
            <li key={`kept:${name}`} className="break-words">
              {i18nT("Kept your action {value0}", { value0: name })}
            </li>
          ))}
        </ul>
      </section>
      <section className="flex flex-col gap-1.5">
        <GroupLabel className="px-0">{i18nT("Left for you")}</GroupLabel>
        {left.length + typeReviews.length === 0 ? (
          <p className="text-body text-muted-foreground">
            {i18nT("Nothing. The app is on the new version.")}
          </p>
        ) : (
          <ul className={LIST} data-testid="update-left">
            {typeReviews.map((change, index) => (
              <li
                key={`type-review:${index}`}
                className="break-words px-3 py-1.5 text-body"
              >
                {change.summary}
              </li>
            ))}
            {left.map((item) => (
              <li
                key={item.source_id}
                className="flex min-w-0 flex-col gap-0.5 px-3 py-1.5"
              >
                <span className="break-words text-body">{item.summary}</span>
                <MissingList missing={item.missing} />
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
