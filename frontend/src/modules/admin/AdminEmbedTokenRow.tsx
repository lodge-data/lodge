import { IconChartBar, IconLoader2, IconTrash } from "@tabler/icons-react";
import { useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { formatNumber } from "@/lib/format";
import { formatDateTime } from "@/lib/utils";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface AdminEmbedToken {
  id: string;
  asset_kind: string;
  asset_id: string;
  content_mode: "snapshot" | "interactive_network";
  expires_at: string | null;
  max_views: number | null;
  view_count: number;
  revoked_at: string | null;
  created_at: string;
  created_by: string | null;
}

interface TelemetrySummary {
  days: number;
  events: number;
  sessions: number;
  views: number;
  graph_loads: number;
  searches: number;
  selections: number;
  neighborhood_expansions: number;
  filter_changes: number;
  cta_clicks: number;
  promotion_clicks: number;
  community_clicks: number;
  errors: number;
  average_session_seconds: number;
  top_selected_entity_types: Array<{
    entity_type: string;
    count: number;
  }>;
}

export function AdminEmbedTokenRow({
  token,
  tenantId,
  onRevoke,
}: {
  token: AdminEmbedToken;
  tenantId: string;
  onRevoke: (tokenId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [summary, setSummary] = useState<TelemetrySummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [expanded, setExpanded] = useState(false);

  async function toggleAnalytics() {
    const next = !expanded;
    setExpanded(next);
    if (!next || summary || loading) return;
    setLoading(true);
    setLoadError(false);
    try {
      const data = await apiFetch<TelemetrySummary>(
        `/embeds/${token.id}/telemetry/summary?days=30`,
        { headers: { "X-Tenant-Id": tenantId } },
      );
      setSummary(data);
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div
      className={`border border-border text-sm ${token.revoked_at ? "opacity-50" : ""}`}
    >
      <div className="flex items-start justify-between gap-4 px-3 py-2.5">
        <div className="min-w-0 flex-1 space-y-0.5">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate font-mono text-xs text-muted-foreground">
              {token.id}
            </span>
            <span className="shrink-0 border border-border px-1.5 py-0.5 text-caption text-muted-foreground">
              {token.content_mode === "interactive_network"
                ? i18nT("Interactive graph")
                : i18nT("Snapshot")}
            </span>
          </div>
          <div className="truncate text-xs text-muted-foreground">
            {i18nT("Publication: {value0}", { value0: token.asset_id })}
          </div>
          <div className="flex flex-wrap items-center gap-3 pt-1 text-xs text-muted-foreground">
            <span>
              {i18nRich("Views: {value0} {value1}", {
                value0: formatNumber(token.view_count),
                value1: token.max_views
                  ? ` / ${formatNumber(token.max_views)}`
                  : "",
              })}
            </span>
            <span>
              {i18nRich("Expires: {value0}", {
                value0: formatDateTime(token.expires_at, i18nT("never")),
              })}
            </span>
            <span>
              {i18nRich("Issued: {value0}", {
                value0: formatDateTime(token.created_at),
              })}
            </span>
            {token.revoked_at && (
              <span className="font-medium text-destructive">
                {i18nRich("Revoked {value0}", {
                  value0: formatDateTime(token.revoked_at),
                })}
              </span>
            )}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {token.content_mode === "interactive_network" && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void toggleAnalytics()}
            >
              {loading ? (
                <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
              ) : (
                <IconChartBar className="mr-1.5 h-4 w-4" />
              )}{" "}
              {i18nRich("Analytics")}
            </Button>
          )}
          {!token.revoked_at && (
            <Button
              size="sm"
              variant="ghost"
              className="text-destructive hover:text-destructive"
              onClick={() => onRevoke(token.id)}
            >
              <IconTrash className="mr-1.5 h-4 w-4" />
              {i18nRich("Revoke")}
            </Button>
          )}
        </div>
      </div>
      {expanded && token.content_mode === "interactive_network" && (
        <div className="border-t border-border bg-muted/20 px-3 py-2">
          {summary ? (
            <>
              <div className="grid grid-cols-3 gap-x-4 gap-y-1 text-xs sm:grid-cols-6">
                <Stat label={defineSourceText("Sessions")} value={summary.sessions} />
                <Stat label={defineSourceText("Views")} value={summary.views} />
                <Stat label={defineSourceText("Searches")} value={summary.searches} />
                <Stat label={defineSourceText("Selections")} value={summary.selections} />
                <Stat
                  label={defineSourceText("Expansions")}
                  value={summary.neighborhood_expansions}
                />
                <Stat label={defineSourceText("Errors")} value={summary.errors} />
                <Stat label={defineSourceText("Promotion")} value={summary.promotion_clicks} />
                <Stat label={defineSourceText("Community")} value={summary.community_clicks} />
              </div>
              <div className="mt-2 text-caption text-muted-foreground">
                {i18nRich("Average session {value0} {value1}", {
                  value0: formatDuration(summary.average_session_seconds),
                  value1:
                    summary.top_selected_entity_types.length > 0
                      ? i18nT(" · Most selected: {types}", {
                          types: summary.top_selected_entity_types
                            .slice(0, 3)
                            .map((item) =>
                              item.entity_type.replace(/_/g, " "),
                            )
                            .join(", "),
                        })
                      : "",
                })}
              </div>
            </>
          ) : loadError ? (
            <div className="text-xs text-destructive">
              {i18nT("Analytics could not be loaded. Close and retry.")}
            </div>
          ) : (
            <div className="text-xs text-muted-foreground">
              {i18nT("Loading 30-day engagement…")}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <div className="text-muted-foreground">{label}</div>
      <div className="font-medium text-foreground">{formatNumber(value)}</div>
    </div>
  );
}

function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  return `${Math.round(seconds / 60)}m`;
}
