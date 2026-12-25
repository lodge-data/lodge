import { Pill } from "@/components/ui/pill";
import { useI18n } from "@/lib/i18n";
import type { AppDataSource } from "./appData";
import { useSourceTableName } from "./useSourceTableName";

export function SourceTableName({ source }: { source: AppDataSource }) {
  return <>{useSourceTableName(source)}</>;
}

/** When the source last turned its rows into records. */
export function SourceLoaded({ source }: { source: AppDataSource }) {
  const { t: i18nT, formatRelativeTime } = useI18n();
  return (
    <>
      {source.refreshed_at
        ? i18nT("Loaded into records {value0}", {
            value0: formatRelativeTime(source.refreshed_at),
          })
        : i18nT("Not loaded yet")}
    </>
  );
}

/**
 * A source's open problems. `explain` adds what each one means and, for
 * changed columns, which ones changed.
 */
export function SourceWarnings({
  source,
  explain = false,
}: {
  source: AppDataSource;
  explain?: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (
    !source.refresh_paused &&
    !source.layout_problem &&
    !source.table_access_updating
  ) {
    return null;
  }
  return (
    <span className="mt-1 flex flex-col items-start gap-1 text-xs text-muted-foreground">
      {source.table_access_updating ? (
        <span className="flex flex-wrap items-center gap-2">
          <Pill tone="accent">{i18nT("Access updating")}</Pill>
          {explain
            ? i18nT(
                "This table's data just changed, so Lodge is re-checking who can see it. It shows here again when that finishes, usually within a few minutes.",
              )
            : null}
        </span>
      ) : null}
      {source.refresh_paused ? (
        <span className="flex flex-wrap items-center gap-2">
          <Pill tone="warn">{i18nT("Refresh paused")}</Pill>
          {explain
            ? i18nT(
                "New rows in this table are not reaching the app until refresh resumes.",
              )
            : null}
        </span>
      ) : null}
      {source.layout_problem ? (
        <span className="flex flex-col items-start gap-1">
          <Pill tone="warn">{i18nT("Source columns changed")}</Pill>
          {explain ? <span>{source.layout_problem}</span> : null}
        </span>
      ) : null}
    </span>
  );
}
