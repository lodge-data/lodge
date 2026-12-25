import {
  IconCircleDashed,
  IconDownload,
  IconRefresh,
  IconShieldCheck,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { formatTimestamp } from "@/lib/formatTimestamp";
import {
  ExposureCard,
  SummaryTile,
  ViewButton,
  categoryMeta,
  categoryNeedsReview,
  exposureAnswer,
  scopedCategories,
  type ReviewView,
  type SecurityReview,
} from "./AdminSecurityReviewComponents";
import { ActionTooltip } from "./UserManagementComponents";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AdminSecurityReview() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [data, setData] = useState<SecurityReview | null>(null);
  const [view, setView] = useState<ReviewView>("needs_review");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiFetch<SecurityReview>("/admin/security-review");
      setData(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const visibleCategories = useMemo(
    () => scopedCategories(data?.categories ?? [], view),
    [data, view],
  );

  const downloadJson = () => {
    if (!data) return;
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `lodge-security-review-${data.collected_at.replace(/[:.]/g, "-")}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const credentialCount =
    data?.categories
      .filter((category) => categoryMeta(category).group === "credentials")
      .reduce((sum, category) => sum + category.active_count, 0) ?? 0;
  const externalCount =
    data?.categories
      .filter((category) => categoryMeta(category).group === "external")
      .reduce((sum, category) => sum + category.active_count, 0) ?? 0;
  const outboundCount =
    data?.categories
      .filter((category) => categoryMeta(category).group === "outbound")
      .reduce((sum, category) => sum + category.active_count, 0) ?? 0;
  const needsReviewCount =
    data?.categories.filter(categoryNeedsReview).length ?? 0;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconShieldCheck className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Security Exposure Review")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={downloadJson}
            disabled={!data}
          >
            <IconDownload className="mr-1 h-3.5 w-3.5" />
            {i18nT("Download JSON")}
          </Button>
          <ActionTooltip label={defineSourceText("Refresh security exposure")}>
            <Button
              size="icon"
              variant="outline"
              onClick={load}
              disabled={loading}
              aria-label={i18nT("Refresh security exposure")}
            >
              <IconRefresh
                className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
              />
            </Button>
          </ActionTooltip>
        </div>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {!data && !error ? (
        <div className="flex-1 p-3">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <IconCircleDashed className="animate-spin" size={14} />
            {i18nT("Loading exposure review...")}
          </div>
        </div>
      ) : null}

      {data ? (
        <>
          <div className="grid gap-3 border-b border-border bg-muted/20 p-3 lg:grid-cols-[minmax(0,1fr)_auto]">
            <div>
              <div className="text-xs font-semibold text-muted-foreground">
                {i18nT("Exposure answer")}
              </div>
              <div className="mt-1 text-xl font-semibold text-foreground">
                {exposureAnswer(data)}
              </div>
              <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
                {i18nT(
                  "Review active credentials, public access paths, and outbound receivers. This page inventories capability surfaces; use each owning page to revoke, rotate, pause, or tighten scope.",
                )}
              </p>
              <div className="mt-2 text-xs text-muted-foreground">
                {i18nRich("Collected at {value0} · Scope: {value1}", {
                  value0: formatTimestamp(data.collected_at),
                  value1: data.tenant_id
                    ? i18nT("current tenant")
                    : i18nT("sysadmin cross-tenant"),
                })}
              </div>
            </div>
            <div className="grid min-w-96 grid-cols-4 gap-2">
              <SummaryTile
                label={defineSourceText("Review")}
                value={needsReviewCount}
                tone="warn"
              />
              <SummaryTile label={defineSourceText("Credentials")} value={credentialCount} />
              <SummaryTile label={defineSourceText("External")} value={externalCount} />
              <SummaryTile label={defineSourceText("Outbound")} value={outboundCount} />
            </div>
          </div>

          <div className="flex flex-wrap gap-2 border-b border-border bg-background px-3 py-2">
            <ViewButton
              view="needs_review"
              active={view}
              count={needsReviewCount}
              onClick={setView}
            >
              {i18nT("Needs review")}
            </ViewButton>
            <ViewButton
              view="credentials"
              active={view}
              count={credentialCount}
              onClick={setView}
            >
              {i18nT("Credentials")}
            </ViewButton>
            <ViewButton
              view="external"
              active={view}
              count={externalCount}
              onClick={setView}
            >
              {i18nT("External access")}
            </ViewButton>
            <ViewButton
              view="outbound"
              active={view}
              count={outboundCount}
              onClick={setView}
            >
              {i18nT("Outbound")}
            </ViewButton>
            <ViewButton
              view="all"
              active={view}
              count={data.categories.length}
              onClick={setView}
            >
              {i18nT("All")}
            </ViewButton>
          </div>

          <div className="flex-1 overflow-auto p-3">
            {visibleCategories.length === 0 ? (
              <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
                {i18nT("No exposure surfaces in this view.")}
              </div>
            ) : (
              <div className="grid gap-3">
                {visibleCategories.map((category) => (
                  <ExposureCard
                    key={i18nT(category.label)}
                    category={category}
                  />
                ))}
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
