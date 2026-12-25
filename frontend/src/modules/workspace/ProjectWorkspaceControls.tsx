import { useI18n, getActiveLocale } from "@/lib/i18n";

export function ResultCount({
  loaded,
  total,
  totalExact,
  ready,
  refreshing,
  queryText,
}: {
  loaded: number;
  total: number;
  totalExact: boolean;
  ready: boolean;
  refreshing: boolean;
  queryText: string;
}) {
  const { t: i18nT } = useI18n();
  if (!ready) return null;
  if (total === 0) {
    return (
      <span
        className="text-muted-foreground hidden text-xs sm:inline"
        data-testid="workspace-result-count"
      >
        {i18nT("No results")}
      </span>
    );
  }
  return (
    <span
      className="text-muted-foreground hidden shrink-0 items-center gap-1 text-xs tabular-nums sm:inline-flex"
      data-testid="workspace-result-count"
      title={
        !totalExact
          ? i18nT("Showing at least {value0}", {
              value0: loaded.toLocaleString(getActiveLocale()),
            })
          : loaded < total
            ? i18nT("Showing {value0} of {value1}", {
                value0: loaded.toLocaleString(getActiveLocale()),
                value1: total.toLocaleString(getActiveLocale()),
              })
            : i18nT("{value0} {value1}", {
                value0: total.toLocaleString(getActiveLocale()),
                value1: total === 1 ? i18nT("result") : i18nT("results"),
              })
      }
    >
      {refreshing ? (
        <span
          className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-r-transparent"
          aria-hidden
        />
      ) : null}
      {!totalExact
        ? i18nT("{value0}+", {
            value0: loaded.toLocaleString(getActiveLocale()),
          })
        : loaded < total
          ? i18nT("{value0}/{value1}", {
              value0: loaded.toLocaleString(getActiveLocale()),
              value1: formatCompactCount(total),
            })
          : i18nT("{count, plural, one {# result} other {# results}}", {
              count: total,
            })}
      {queryText && i18nT('for "{value0}"', { value0: queryText })}
    </span>
  );
}

function formatCompactCount(value: number): string {
  const absolute = Math.abs(value);
  if (absolute >= 1_000_000_000) return `${trimCount(value / 1_000_000_000)}b`;
  if (absolute >= 1_000_000) return `${trimCount(value / 1_000_000)}m`;
  if (absolute >= 1_000) return `${trimCount(value / 1_000)}k`;
  return value.toLocaleString(getActiveLocale());
}

function trimCount(value: number): string {
  return value.toFixed(value >= 10 ? 0 : 1).replace(/\.0$/, "");
}
