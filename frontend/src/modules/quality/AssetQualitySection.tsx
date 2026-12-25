import {
  IconAlertTriangle,
  IconCheck,
  IconChevronRight,
  IconLoader2,
  IconPlayerPlay,
  IconShieldCheck,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  AssetInfoSection,
  AssetInfoToolSkeleton,
} from "@/modules/asset-info/AssetInfoLayout";
import type { AssetKind } from "@/modules/workspace/api";
import {
  fetchAssetQuality,
  runAssetQuality,
  type AssetQualityResponse,
  type QualityRun,
} from "./api";
import { buildRuleTrends, extractFailureSamples } from "./display";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

interface AssetQualitySectionProps {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
  initialData?: AssetQualityResponse | null;
}

/** Per-asset data quality tab.
 *
 * Hides itself entirely when the asset has no rules — information
 * pages stay clean until an admin configures a rule. When rules
 * exist, renders a rule-by-rule status list plus a recent-history
 * timeline. The "Run now" button triggers on-demand evaluation via
 * the ``/quality/run`` POST. */
export function AssetQualitySection({
  projectId,
  assetKind,
  assetId,
  initialData,
}: AssetQualitySectionProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [state, setState] = useState<
    | { status: "loading" }
    | { status: "ready"; data: AssetQualityResponse }
    | { status: "error"; message: LocalizedText }
  >(
    initialData
      ? { status: "ready", data: initialData }
      : { status: "loading" },
  );
  const [running, setRunning] = useState(false);

  useEffect(() => {
    let cancelled = false;
    if (initialData) {
      setState({ status: "ready", data: initialData });
      return;
    }
    setState({ status: "loading" });
    if (!assetId) return;
    fetchAssetQuality(assetKind, assetId)
      .then((data) => {
        if (!cancelled) setState({ status: "ready", data });
      })
      .catch((err) => {
        if (!cancelled)
          setState({
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load quality"),
          });
      });
    return () => {
      cancelled = true;
    };
  }, [assetKind, assetId, initialData]);

  const runNow = useCallback(async () => {
    if (!assetId) return;
    setRunning(true);
    try {
      const data = await runAssetQuality(assetKind, assetId);
      setState({ status: "ready", data });
      toast.success(
        i18nT("Ran {value0} rule(s)", {
          value0: data.rules.filter((r) => r.enabled).length,
        }),
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Run failed"));
    } finally {
      setRunning(false);
    }
  }, [assetId, assetKind, i18nT]);

  if (!projectId || !assetId) return null;
  if (state.status === "loading")
    return <AssetInfoToolSkeleton rows={4} compact />;
  if (state.status === "error") {
    return (
      <div className="min-w-0">
        <AssetInfoSection
          title={i18nT("Data quality")}
          data-testid="asset-quality-section"
        >
          <div className="text-sm text-destructive">{i18nT(state.message)}</div>
        </AssetInfoSection>
      </div>
    );
  }
  // Hide entirely when the asset has no rules — info pages stay
  // clean until someone configures a check.
  if (state.data.rules.length === 0) return null;

  return (
    <div className="min-w-0">
      <AssetInfoSection
        title={i18nT("Data quality")}
        icon={<IconShieldCheck className="h-4 w-4" />}
        data-testid="asset-quality-section"
        action={
          <Button
            size="xs"
            variant="outline"
            onClick={runNow}
            disabled={running}
            data-testid="asset-quality-run"
          >
            {running ? (
              <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerPlay className="mr-1 h-3.5 w-3.5" />
            )}{" "}
            {i18nRich("Run now")}
          </Button>
        }
      >
        <div className="space-y-3">
          <RulesList data={state.data} />
          <QualityTrendChart data={state.data} />
          <FailureSamples runs={state.data.runs} />
          <RunsTimeline runs={state.data.runs} />
        </div>
      </AssetInfoSection>
    </div>
  );
}

function RulesList({ data }: { data: AssetQualityResponse }) {
  const { t: i18nT } = useI18n();
  return (
    <ul className="divide-border divide-y" data-testid="asset-quality-rules">
      {data.rules.map((rule) => {
        const latest = data.latest_by_rule[rule.id];
        return (
          <li
            key={rule.id}
            className="flex items-start gap-3 py-2"
            data-testid={`asset-quality-rule-${rule.id}`}
          >
            <OutcomeIcon outcome={latest?.outcome} />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="text-foreground text-sm font-medium">
                  {rule.name}
                </span>
                <span className="text-muted-foreground text-caption uppercase tracking-wide">
                  {rule.rule_type}
                </span>
                {!rule.enabled && (
                  <span className="text-muted-foreground text-caption italic">
                    {i18nT("disabled")}
                  </span>
                )}
              </div>
              {rule.description && (
                <div className="text-muted-foreground text-xs">
                  {rule.description}
                </div>
              )}
              {latest?.message && (
                <div className="text-muted-foreground mt-0.5 text-caption">
                  {latest.message}
                </div>
              )}
              {!latest && (
                <div className="text-muted-foreground mt-0.5 text-caption italic">
                  {i18nT("Not yet evaluated")}
                </div>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function outcomeClass(outcome: QualityRun["outcome"]): string {
  if (outcome === "pass") return "bg-emerald-500";
  if (outcome === "fail") return "bg-destructive";
  return "bg-amber-400";
}

function QualityTrendChart({ data }: { data: AssetQualityResponse }) {
  const { t: i18nT } = useI18n();
  const trends = buildRuleTrends(data);
  if (trends.length === 0) return null;
  return (
    <div data-testid="asset-quality-trends">
      <div className="text-muted-foreground mb-1.5 text-caption font-medium uppercase tracking-wide">
        {i18nT("Trends")}
      </div>
      <div className="space-y-2">
        {trends.map((trend) => (
          <div
            key={trend.ruleId}
            className="grid grid-cols-[minmax(8rem,1fr)_minmax(8rem,14rem)] items-center gap-3"
          >
            <div className="truncate text-xs text-foreground">
              {trend.ruleName}
            </div>
            <div
              className="flex h-7 items-end gap-0.5"
              aria-label={i18nT("{value0} quality trend", {
                value0: trend.ruleName,
              })}
            >
              {trend.runs.map((run) => (
                <span
                  key={run.id}
                  className={`block w-full min-w-1 rounded-sm ${outcomeClass(run.outcome)}`}
                  style={{ height: run.outcome === "pass" ? "35%" : "100%" }}
                  title={i18nT("{value0} at {value1}", {
                    value0: run.outcome,
                    value1: new Date(run.ran_at).toLocaleString(
                      getActiveLocale(),
                    ),
                  })}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function FailureSamples({ runs }: { runs: QualityRun[] }) {
  const { t: i18nT } = useI18n();
  const runsWithSamples = runs
    .filter((run) => run.outcome !== "pass")
    .map((run) => ({ run, samples: extractFailureSamples(run) }))
    .filter((entry) => entry.samples.length > 0)
    .slice(0, 3);

  if (runsWithSamples.length === 0) return null;

  return (
    <div data-testid="asset-quality-failure-samples">
      <div className="text-muted-foreground mb-1.5 text-caption font-medium uppercase tracking-wide">
        {i18nT("Failure samples")}
      </div>
      <div className="space-y-2">
        {runsWithSamples.map(({ run, samples }) => (
          <details
            key={run.id}
            className="rounded border border-border bg-muted/20 px-2 py-1.5"
          >
            <summary className="flex cursor-pointer list-none items-center gap-2 text-xs">
              <IconChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
              <span className="font-medium text-foreground">
                {run.rule_name}
              </span>
              <span className="text-muted-foreground">{run.outcome}</span>
              <span className="ml-auto font-mono text-caption text-muted-foreground">
                {new Date(run.ran_at).toLocaleString(getActiveLocale())}
              </span>
            </summary>
            <div className="mt-2 space-y-2">
              {samples.map((sample) => (
                <div key={sample.label}>
                  <div className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
                    {sample.label}
                  </div>
                  <ul className="mt-1 space-y-1">
                    {sample.values.map((value, index) => (
                      <li
                        key={`${sample.label}-${index}`}
                        className="overflow-hidden text-ellipsis rounded bg-background px-2 py-1 font-mono text-caption text-foreground"
                        title={value}
                      >
                        {value}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </details>
        ))}
      </div>
    </div>
  );
}

function OutcomeIcon({ outcome }: { outcome?: QualityRun["outcome"] }) {
  if (outcome === "pass") {
    return <IconCheck className="text-emerald-400 h-4 w-4 shrink-0" />;
  }
  if (outcome === "fail") {
    return <IconX className="text-destructive h-4 w-4 shrink-0" />;
  }
  if (outcome === "error") {
    return <IconAlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />;
  }
  // Unknown / not-yet-evaluated — muted dot.
  return (
    <div className="mt-1 h-2 w-2 shrink-0 rounded-full bg-muted-foreground/40" />
  );
}

function RunsTimeline({ runs }: { runs: QualityRun[] }) {
  const { t: i18nT } = useI18n();
  if (runs.length === 0) return null;
  return (
    <div>
      <div className="text-muted-foreground mb-1.5 text-caption font-medium uppercase tracking-wide">
        {i18nT("Recent runs")}
      </div>
      <ul className="space-y-1 text-xs" data-testid="asset-quality-timeline">
        {runs.slice(0, 10).map((run) => (
          <li
            key={run.id}
            className="flex items-center gap-2"
            data-testid={`asset-quality-run-${run.id}`}
          >
            <OutcomeIcon outcome={run.outcome} />
            <span className="text-foreground font-mono">{run.rule_name}</span>
            <span className="text-muted-foreground text-caption">
              {run.outcome}
            </span>
            <span className="text-muted-foreground ml-auto font-mono text-caption">
              {new Date(run.ran_at).toLocaleString(getActiveLocale())}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
