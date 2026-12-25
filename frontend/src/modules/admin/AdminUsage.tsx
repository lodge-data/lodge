import { IconCoin, IconRefresh } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import { formatUsd } from "@/lib/format";
import { formatCompactNumber } from "@/lib/i18n/format";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface ActiveModelUsageResponse {
  role: string;
  model_id: string;
  provider: string | null;
  display_name: string | null;
  input_price_per_1m: number | null;
  output_price_per_1m: number | null;
  supports_embedding: boolean;
  available_in_registry: boolean;
}

interface UsageTotalsResponse {
  call_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_input_cost_usd: number;
  total_output_cost_usd: number;
  total_cost_usd: number;
  chat_call_count: number;
  chat_tokens: number;
  chat_cost_usd: number;
  embedding_call_count: number;
  embedding_tokens: number;
  embedding_cost_usd: number;
}

interface UserUsageResponse {
  user_id: string | null;
  user_email: string | null;
  call_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  percent_of_monthly_cap: number | null;
}

interface ModelUsageResponse {
  provider: string;
  model_id: string;
  display_name: string | null;
  supports_embedding: boolean;
  call_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_input_cost_usd: number;
  total_output_cost_usd: number;
  total_cost_usd: number;
  input_price_per_1m: number | null;
  output_price_per_1m: number | null;
}

interface RecentUsageResponse {
  created_at: string;
  user_email: string | null;
  provider: string;
  model_id: string;
  input_tokens: number;
  output_tokens: number;
  total_cost_usd: number;
  conversation_id: string | null;
}

interface UsageSummaryResponse {
  month_start_iso: string;
  max_monthly_cost_usd_per_user: number;
  token_limits_enabled: boolean;
  totals: UsageTotalsResponse;
  active_models: ActiveModelUsageResponse[];
  models: ModelUsageResponse[];
  recent: RecentUsageResponse[];
  users: UserUsageResponse[];
}

function formatTokens(value: number): string {
  return formatCompactNumber(value);
}

function formatMonth(iso: string): string {
  try {
    // The billing month starts at a UTC instant; formatted in a timezone
    // behind UTC, October 1 00:00Z reads as September.
    return new Date(iso).toLocaleDateString(getActiveLocale(), {
      year: "numeric",
      month: "long",
      timeZone: "UTC",
    });
  } catch {
    return iso;
  }
}

function formatDateTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(getActiveLocale());
}

function formatPrice(value: number | null): string {
  return value === null ? "not priced" : `${formatUsd(value)} / 1M`;
}

function principalLabel(user: UserUsageResponse | RecentUsageResponse): string {
  if (user.user_email) return user.user_email;
  return defineSourceText("System / background work");
}

export function AdminUsage() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [summary, setSummary] = useState<UsageSummaryResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<UsageSummaryResponse>("/admin/usage");
      setSummary(data);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load usage"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const cap = summary?.max_monthly_cost_usd_per_user ?? 0;
  const capActive = cap > 0;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconCoin className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Model Usage")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="border-b border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
        {summary ? (
          <>
            <span className="font-semibold text-foreground">
              {formatMonth(summary.month_start_iso)}
            </span>{" "}
            {i18nT("· Model spend")}
            {formatUsd(summary.totals.total_cost_usd)} ·{" "}
            {capActive ? (
              <>
                {i18nT("Monthly cap per user (deployment-wide):")}
                {formatUsd(cap)}
              </>
            ) : (
              <>{i18nT("No monthly cost cap (deployment-wide)")}</>
            )}
          </>
        ) : (
          i18nT("Loading...")
        )}
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        {summary ? (
          <>
            <section className="grid gap-2 md:grid-cols-4">
              <MetricCard
                label={defineSourceText("Month spend")}
                value={formatUsd(summary.totals.total_cost_usd)}
                detail={defineSourceText("{value0} calls", {
                  value0:
                    summary.totals.call_count.toLocaleString(getActiveLocale()),
                })}
              />
              <MetricCard
                label={defineSourceText("Total tokens")}
                value={formatTokens(summary.totals.total_tokens)}
                detail={defineSourceText("{value0} in · {value1} out", {
                  value0: formatTokens(summary.totals.total_input_tokens),
                  value1: formatTokens(summary.totals.total_output_tokens),
                })}
              />
              <MetricCard
                label={defineSourceText("Chat models")}
                value={formatUsd(summary.totals.chat_cost_usd)}
                detail={defineSourceText("{value0} tokens", {
                  value0: formatTokens(summary.totals.chat_tokens),
                })}
              />
              <MetricCard
                label={defineSourceText("Embedding models")}
                value={formatUsd(summary.totals.embedding_cost_usd)}
                detail={defineSourceText("{value0} tokens", {
                  value0: formatTokens(summary.totals.embedding_tokens),
                })}
              />
            </section>

            <section className="rounded border border-border bg-background p-3">
              <div className="mb-3 flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">
                  {i18nT("Current model pricing (deployment-wide)")}
                </h2>
                <span className="text-xs text-muted-foreground">
                  {i18nT("Prices come from the model registry")}
                </span>
              </div>
              <div className="grid gap-2 md:grid-cols-2">
                {summary.active_models.map((model) => (
                  <div
                    key={model.role}
                    className="rounded border border-border bg-muted/20 p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-medium capitalize">
                        {model.role}
                      </p>
                      <span
                        className={`rounded px-2 py-0.5 text-xs ${
                          model.available_in_registry
                            ? "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400"
                            : "bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300"
                        }`}
                      >
                        {model.available_in_registry
                          ? i18nT("priced")
                          : i18nT("not in registry")}
                      </span>
                    </div>
                    <p className="mt-1 truncate font-mono text-xs text-muted-foreground">
                      {model.provider
                        ? i18nT("{value0}:", { value0: model.provider })
                        : ""}
                      {model.model_id || i18nT("not configured")}
                    </p>
                    <div className="mt-2 grid grid-cols-2 gap-2 text-xs">
                      <MiniStat
                        label={defineSourceText("Input")}
                        value={formatPrice(model.input_price_per_1m)}
                      />
                      <MiniStat
                        label={defineSourceText("Output")}
                        value={formatPrice(model.output_price_per_1m)}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <section className="rounded border border-border bg-background p-3">
              <h2 className="mb-3 text-sm font-semibold">
                {i18nT("Model breakdown")}
              </h2>
              {summary.models.length === 0 ? (
                <EmptyState
                  label={defineSourceText(
                    "No model usage recorded this month.",
                  )}
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-muted/30 text-muted-foreground">
                      <tr>
                        <th className="px-2 py-2 text-left">
                          {i18nT("Model")}
                        </th>
                        <th className="px-2 py-2 text-right">
                          {i18nT("Calls")}
                        </th>
                        <th className="px-2 py-2 text-right">
                          {i18nT("Input tokens")}
                        </th>
                        <th className="px-2 py-2 text-right">
                          {i18nT("Output tokens")}
                        </th>
                        <th className="px-2 py-2 text-right">
                          {i18nT("Input cost")}
                        </th>
                        <th className="px-2 py-2 text-right">
                          {i18nT("Output cost")}
                        </th>
                        <th className="px-2 py-2 text-right">
                          {i18nT("Total")}
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {summary.models.map((model) => (
                        <tr
                          key={`${model.provider}:${model.model_id}`}
                          className="border-t border-border"
                        >
                          <td className="px-2 py-2">
                            <div className="flex items-center gap-2">
                              <span className="font-medium">
                                {model.display_name ?? model.model_id}
                              </span>
                              {model.supports_embedding && (
                                <span className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
                                  {i18nT("embedding")}
                                </span>
                              )}
                            </div>
                            <div className="font-mono text-caption text-muted-foreground">
                              {model.provider}:{model.model_id}
                            </div>
                          </td>
                          <td className="px-2 py-2 text-right font-mono">
                            {model.call_count.toLocaleString(getActiveLocale())}
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-muted-foreground">
                            {formatTokens(model.total_input_tokens)}
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-muted-foreground">
                            {formatTokens(model.total_output_tokens)}
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-muted-foreground">
                            {formatUsd(model.total_input_cost_usd)}
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-muted-foreground">
                            {formatUsd(model.total_output_cost_usd)}
                          </td>
                          <td className="px-2 py-2 text-right font-mono font-semibold">
                            {formatUsd(model.total_cost_usd)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
              <div className="rounded border border-border bg-background p-3">
                <h2 className="mb-3 text-sm font-semibold">
                  {i18nT("User spend")}
                </h2>
                {summary.users.length === 0 ? (
                  <EmptyState
                    label={defineSourceText(
                      "No user-attributed calls recorded this month.",
                    )}
                  />
                ) : (
                  <div className="space-y-2">
                    {summary.users.map((user) => {
                      const pct = user.percent_of_monthly_cap ?? 0;
                      const overLimit = capActive && pct >= 100;
                      const nearLimit = capActive && pct >= 80 && pct < 100;
                      return (
                        <div
                          key={user.user_id ?? "system"}
                          className="rounded border border-border p-2"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <p className="truncate text-sm font-medium">
                              {principalLabel(user)}
                            </p>
                            <span className="font-mono text-sm">
                              {formatUsd(user.total_cost_usd)}
                            </span>
                          </div>
                          <div className="mt-1 flex flex-wrap gap-3 text-xs text-muted-foreground">
                            <span>
                              {i18nRich("{value0} calls", {
                                value0:
                                  user.call_count.toLocaleString(
                                    getActiveLocale(),
                                  ),
                              })}
                            </span>
                            <span>
                              {i18nRich("{value0} input", {
                                value0: formatTokens(user.total_input_tokens),
                              })}
                            </span>
                            <span>
                              {i18nRich("{value0} output", {
                                value0: formatTokens(user.total_output_tokens),
                              })}
                            </span>
                            {capActive && (
                              <span
                                className={
                                  overLimit
                                    ? "text-destructive"
                                    : nearLimit
                                      ? "text-amber-600 dark:text-amber-400"
                                      : ""
                                }
                              >
                                {i18nRich("{value0} % of cap", {
                                  value0: pct.toFixed(0),
                                })}
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="rounded border border-border bg-background p-3">
                <h2 className="mb-3 text-sm font-semibold">
                  {i18nT("Recent calls")}
                </h2>
                {summary.recent.length === 0 ? (
                  <EmptyState
                    label={defineSourceText("No calls recorded this month.")}
                  />
                ) : (
                  <div className="max-h-[420px] space-y-2 overflow-y-auto pr-1">
                    {summary.recent.map((row, index) => (
                      <div
                        key={`${row.created_at}-${index}`}
                        className="rounded border border-border bg-muted/20 p-2 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-medium">
                            {principalLabel(row)}
                          </span>
                          <span className="font-mono">
                            {formatUsd(row.total_cost_usd)}
                          </span>
                        </div>
                        <p className="mt-1 truncate font-mono text-caption text-muted-foreground">
                          {row.provider}:{row.model_id}
                        </p>
                        <p className="mt-1 text-muted-foreground">
                          {i18nT(
                            "{value0} · {value1} {value2} {value3} tokens",
                            {
                              value0: formatDateTime(row.created_at),
                              value1: " ",
                              value2: formatTokens(
                                row.input_tokens + row.output_tokens,
                              ),
                              value3: " ",
                            },
                          )}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </>
        ) : null}
      </div>
    </div>
  );
}

function MetricCard({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <p className="truncate text-caption font-medium text-muted-foreground">
        {label}
      </p>
      <p className="mt-0.5 truncate text-sm font-semibold leading-5">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{detail}</p>
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-border bg-background px-2 py-1">
      <p className="text-caption text-muted-foreground">
        {label}
      </p>
      <p className="font-mono text-xs">{value}</p>
    </div>
  );
}

function EmptyState({ label }: { label: string }) {
  return (
    <div className="rounded border border-dashed border-border px-3 py-6 text-center text-sm text-muted-foreground">
      {label}
    </div>
  );
}
