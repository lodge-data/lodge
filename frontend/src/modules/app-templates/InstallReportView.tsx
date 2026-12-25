import { GroupLabel } from "@/components/ui/group-label";
import { useI18n } from "@/lib/i18n";

import type { AppTemplateInstallReport } from "./api";
import { createdLines, needsFitKindLabel } from "./installReport";
import { MissingList, ROW_LIST } from "./MissingList";

/** What the install created and what still needs fitting, in plain words. */
export function InstallReportView({
  report,
}: {
  report: AppTemplateInstallReport;
}) {
  const { t: i18nT } = useI18n();
  const created = createdLines(report.created);
  return (
    <div className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto">
      <section className="flex flex-col gap-1.5">
        <GroupLabel className="px-0">{i18nT("Installed")}</GroupLabel>
        {created.length === 0 ? (
          <p className="text-body text-muted-foreground">
            {i18nT("The app, with nothing else new.")}
          </p>
        ) : (
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-body">
            {created.map((line) => (
              <li key={line.key}>
                <span className="font-medium tabular-nums">{line.count}</span>{" "}
                {i18nT(line.label)}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="flex flex-col gap-1.5">
        <GroupLabel className="px-0">{i18nT("Needs fitting")}</GroupLabel>
        {report.needs_fit.length === 0 ? (
          <p className="text-body text-muted-foreground">
            {i18nT(
              "Everything fit this project. The agent still checks the app against your data.",
            )}
          </p>
        ) : (
          <ul className={ROW_LIST} data-testid="install-needs-fit">
            {report.needs_fit.map((item) => (
              <li
                key={`${item.kind}:${item.name}`}
                className="flex min-w-0 flex-col gap-0.5 px-3 py-2"
              >
                <div className="text-body">
                  <span className="text-muted-foreground">
                    {i18nT(needsFitKindLabel(item.kind))}
                  </span>{" "}
                  <span className="font-medium">{item.name}</span>
                </div>
                <MissingList missing={item.missing} />
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
