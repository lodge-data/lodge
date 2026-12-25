import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { StructuredJsonViewer } from "@/modules/admin/adminUxControls";
import type { QualityRule, RuleTypeDefinition } from "./AdminQualityRules";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

function formatConfigValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    return defineSourceText("{count, plural, one {# item} other {# items}}", {
      count: value.length,
    });
  }
  return "object";
}

export function RuleConfigSummary({
  rule,
  definition,
}: {
  rule: QualityRule;
  definition?: RuleTypeDefinition;
}) {
  const { t: i18nT } = useI18n();
  if (!rule.config || Object.keys(rule.config).length === 0) {
    return <span className="text-muted-foreground">{i18nT("No config")}</span>;
  }

  const schemaProperties = definition?.config_schema.properties ?? {};
  const entries = Object.entries(rule.config);
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap gap-1">
        {entries.slice(0, 4).map(([key, value]) => {
          const label = schemaProperties[key]?.title ?? key.replace(/_/g, " ");
          return (
            <span
              key={key}
              className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption"
              title={formatConfigValue(value)}
            >
              <span className="text-muted-foreground">{label}:</span>{" "}
              {formatConfigValue(value)}
            </span>
          );
        })}
        {entries.length > 4 ? (
          <span className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
            +{entries.length - 4}
          </span>
        ) : null}
      </div>
      <details>
        <summary className="cursor-pointer text-caption text-muted-foreground hover:text-foreground">
          {i18nT("View config")}
        </summary>
        <div className="mt-1">
          <StructuredJsonViewer value={rule.config} />
        </div>
      </details>
    </div>
  );
}

interface ColumnStatistics {
  column_name: string;
  data_source: string;
  row_count: number;
  non_null_count: number;
  null_count: number;
  distinct_non_null_count: number;
  duplicate_non_null_count: number;
  min_value: unknown;
  max_value: unknown;
  sample_values: unknown[];
  duplicate_value_sample: unknown[];
}

export function ColumnStatsPreview({
  tableId,
  columnName,
}: {
  tableId: string;
  columnName: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [stats, setStats] = useState<ColumnStatistics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(async () => {
      if (cancelled) return;
      setLoading(true);
      setError(null);
      try {
        const data = await apiFetch<ColumnStatistics>(
          `/tables/${tableId}/columns/${encodeURIComponent(columnName)}/stats`,
        );
        if (!cancelled) setStats(data);
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : defineSourceText("Failed to load stats"));
        setStats(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [tableId, columnName]);

  if (loading && !stats) {
    return (
      <div className="mt-2 rounded border border-dashed border-border p-2 text-caption text-muted-foreground">
        {i18nT("Loading column stats...")}
      </div>
    );
  }
  if (error) {
    return (
      <div className="mt-2 rounded border border-destructive/30 bg-destructive/10 p-2 text-caption text-destructive">
        {error}
      </div>
    );
  }
  if (!stats) return null;
  return (
    <div className="mt-2 rounded border border-border bg-muted/20 p-2 text-caption">
      <div className="mb-1 flex items-baseline justify-between">
        <span className="text-caption font-semibold uppercase tracking-wide text-muted-foreground">
          {columnName}
        </span>
        <span className="text-caption text-muted-foreground">
          {stats.data_source}
        </span>
      </div>
      <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 sm:grid-cols-4">
        <StatCell
          label={defineSourceText("Rows")}
          value={stats.row_count.toLocaleString(getActiveLocale())}
        />
        <StatCell
          label={defineSourceText("Non-null")}
          value={stats.non_null_count.toLocaleString(getActiveLocale())}
        />
        <StatCell
          label={defineSourceText("Null")}
          value={stats.null_count.toLocaleString(getActiveLocale())}
        />
        <StatCell
          label={defineSourceText("Distinct")}
          value={stats.distinct_non_null_count.toLocaleString(
            getActiveLocale(),
          )}
        />
        <StatCell label={defineSourceText("Min")} value={formatStat(stats.min_value)} />
        <StatCell label={defineSourceText("Max")} value={formatStat(stats.max_value)} />
        <StatCell
          label={defineSourceText("Duplicates")}
          value={stats.duplicate_non_null_count.toLocaleString(
            getActiveLocale(),
          )}
        />
        <StatCell label={defineSourceText("Samples")} value={`${stats.sample_values.length}`} />
      </div>
      {stats.sample_values.length > 0 && (
        <div className="mt-1.5 truncate text-caption text-muted-foreground">
          {i18nRich("Samples: {value0}", {
            value0: stats.sample_values.slice(0, 8).map(formatStat).join(", "),
          })}
        </div>
      )}
    </div>
  );
}

function StatCell({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[9px] uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="font-mono text-foreground">{value}</div>
    </div>
  );
}

function formatStat(value: unknown): string {
  if (value === null || value === undefined) return "-";
  if (typeof value === "string")
    return value.length > 32 ? `${value.slice(0, 32)}...` : value;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return "[complex]";
  }
}

export function RuleScheduleSummary({ rule }: { rule: QualityRule }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const cadence = rule.schedule_cron?.trim() || "global";
  return (
    <div className="space-y-0.5 text-caption">
      <div
        className={
          rule.schedule_cron
            ? "font-mono text-foreground"
            : "italic text-muted-foreground"
        }
        title={
          rule.schedule_cron
            ? i18nT("Per-rule cron override")
            : i18nT("Falls back to the global scheduled-quality cadence")
        }
      >
        {cadence}
      </div>
      {rule.next_scheduled_run_at && (
        <div className="text-muted-foreground">
          {i18nRich("Next: {value0}", {
            value0: new Date(rule.next_scheduled_run_at).toLocaleString(
              getActiveLocale(),
            ),
          })}
        </div>
      )}
      {rule.last_scheduled_run_at && (
        <div className="text-muted-foreground">
          {i18nRich("Last: {value0}", {
            value0: new Date(rule.last_scheduled_run_at).toLocaleString(
              getActiveLocale(),
            ),
          })}
        </div>
      )}
      {rule.next_retry_at && (
        <div className="text-amber-600 dark:text-amber-400">
          {i18nRich("Retry # {value0} at {value1}", {
            value0: rule.retry_count,
            value1: new Date(rule.next_retry_at).toLocaleString(
              getActiveLocale(),
            ),
          })}
        </div>
      )}
    </div>
  );
}

export function LabeledInput({
  label,
  value,
  onChange,
  placeholder,
  className,
  testId,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  className?: string;
  testId?: string;
}) {
  return (
    <label className={className}>
      <div className="text-caption text-muted-foreground">
        {label}
      </div>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 text-xs"
        data-testid={testId}
      />
    </label>
  );
}
