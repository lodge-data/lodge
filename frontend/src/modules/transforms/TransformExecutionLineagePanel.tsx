import {
  IconArrowRight,
  IconGitCommit,
  IconPlayerPlay,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { formatBytes } from "@/lib/i18n/format";
import {
  AssetInfoSection,
  AssetInfoToolSkeleton,
} from "@/modules/asset-info/AssetInfoLayout";
import { AssetLineageSection } from "@/modules/lineage/AssetLineageSection";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import {
  fetchTransformExecutionLineage,
  type TransformExecutionLineageResponse,
  type TransformExecutionLineageRun,
  type TransformLineageAssetRef,
} from "./api";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

export type TransformRunHistoryState =
  | { status: "loading" }
  | { status: "ready"; data: TransformExecutionLineageResponse }
  | { status: "error"; message: LocalizedText };

const DataTableLogo = ASSET_KIND_LOGOS.datatable;

interface TransformExecutionLineagePanelProps {
  projectId: string;
  transformId: string;
  reloadKey: number;
}

/** Transform lineage tab: the shared asset lineage graph focused on the
 * transform (inputs upstream, outputs and their consumers downstream),
 * with the transform's execution run history beneath it. */
export function TransformExecutionLineagePanel({
  projectId,
  transformId,
  reloadKey,
}: TransformExecutionLineagePanelProps) {
  return (
    <div
      className="flex min-h-0 flex-col gap-4 overflow-auto"
      data-testid="transform-execution-lineage"
    >
      <AssetLineageSection
        key={reloadKey}
        projectId={projectId}
        assetKind="transform"
        assetId={transformId}
      />
      <TransformRunHistory
        projectId={projectId}
        transformId={transformId}
        reloadKey={reloadKey}
      />
    </div>
  );
}

function TransformRunHistory({
  projectId,
  transformId,
  reloadKey,
}: TransformExecutionLineagePanelProps) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<TransformRunHistoryState>({
    status: "loading",
  });

  useEffect(() => {
    const controller = new AbortController();
    fetchTransformExecutionLineage(transformId, {
      limit: 25,
      signal: controller.signal,
    })
      .then((data) => setState({ status: "ready", data }))
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setState({
          status: "error",
          message:
            err instanceof Error
              ? err.message
              : defineText("Failed to load transform lineage"),
        });
      });
    return () => controller.abort();
  }, [reloadKey, transformId]);

  return (
    <AssetInfoSection
      title={i18nT("Execution runs")}
      icon={<IconPlayerPlay className="h-4 w-4 text-muted-foreground" />}
      contentClassName="max-h-none overflow-visible pr-0"
      data-testid="transform-execution-runs"
    >
      <TransformRunHistoryContent projectId={projectId} state={state} />
    </AssetInfoSection>
  );
}

/** Run history body for each load state; separate from the fetch so the
 * rendering is testable without a DOM. */
export function TransformRunHistoryContent({
  projectId,
  state,
}: {
  projectId: string;
  state: TransformRunHistoryState;
}) {
  const { t: i18nT } = useI18n();
  if (state.status === "loading") {
    return (
      <div data-testid="transform-execution-lineage-loading">
        <AssetInfoToolSkeleton rows={3} />
      </div>
    );
  }
  if (state.status === "error") {
    return (
      <div
        className="text-destructive rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm"
        data-testid="transform-execution-lineage-error"
      >
        {i18nT(state.message)}
      </div>
    );
  }
  if (state.data.runs.length === 0) {
    return (
      <div
        className="text-muted-foreground rounded-md border border-dashed p-4 text-sm"
        data-testid="transform-execution-lineage-empty"
      >
        {i18nT("No transform runs have been recorded.")}
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {state.data.runs.map((run) => (
        <RunRow
          key={run.id}
          projectId={projectId}
          output={state.data.output}
          run={run}
        />
      ))}
    </div>
  );
}

function RunRow({
  projectId,
  output,
  run,
}: {
  projectId: string;
  output: TransformLineageAssetRef | null;
  run: TransformExecutionLineageRun;
}) {
  const { rich: i18nRich } = useI18n();
  const outcomeTone =
    run.outcome === "success"
      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
      : "border-destructive/40 bg-destructive/10 text-destructive";
  return (
    <article
      className="rounded-md border p-3"
      data-testid={`transform-lineage-run-${run.id}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
            <span
              className={`rounded border px-2 py-0.5 text-xs ${outcomeTone}`}
            >
              {run.outcome}
            </span>
            <span>{formatDate(run.emitted_at)}</span>
            <Badge variant="outline">{run.kind}</Badge>
          </div>
          <div className="text-muted-foreground mt-1 flex flex-wrap items-center gap-2 text-xs">
            <span>{formatDuration(run.duration_ms)}</span>
            {run.output_row_count !== null && (
              <span>
                {i18nRich("{value0} rows", {
                  value0:
                    run.output_row_count.toLocaleString(getActiveLocale()),
                })}
              </span>
            )}
            {run.output_bytes !== null && (
              <span>{formatBytes(run.output_bytes)}</span>
            )}
            {run.runner_exit_code !== null && (
              <span>
                {i18nRich("exit {value0}", { value0: run.runner_exit_code })}
              </span>
            )}
          </div>
        </div>
        <VersionBadge run={run} />
      </div>
      {run.materialization && (
        <div className="text-muted-foreground mt-3 flex flex-wrap items-center gap-2 text-xs">
          <DataTableLogo className="h-3.5 w-3.5" />
          {i18nRich("<tag0>Materialized {value0}</tag0>", {
            value0: formatDate(run.materialization.emitted_at),
            tag0: (chunks) => <span>{chunks}</span>,
          })}
          {run.materialization.row_count !== null && (
            <span>
              {i18nRich("{value0} rows", {
                value0:
                  run.materialization.row_count.toLocaleString(
                    getActiveLocale(),
                  ),
              })}
            </span>
          )}
          <IconArrowRight className="h-3.5 w-3.5" />
          <AssetLink
            projectId={projectId}
            asset={{
              kind: run.materialization.asset_kind,
              id: run.materialization.asset_id,
              name:
                output?.id === run.materialization.asset_id
                  ? output.name
                  : defineSourceText("Output table"),
            }}
          />
        </div>
      )}
    </article>
  );
}

function VersionBadge({ run }: { run: TransformExecutionLineageRun }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (!run.version) {
    return (
      <span className="text-muted-foreground text-xs">
        {i18nT("No checkpoint linked")}
      </span>
    );
  }
  return (
    <div className="flex shrink-0 items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
      <IconGitCommit className="h-3.5 w-3.5" />
      {i18nRich("<tag0>v {value0}</tag0>", {
        value0: run.version.version_number,
        tag0: (chunks) => <span>{chunks}</span>,
      })}
      {run.version.label && (
        <span className="text-muted-foreground">{run.version.label}</span>
      )}
    </div>
  );
}

function AssetLink({
  projectId,
  asset,
}: {
  projectId: string;
  asset: TransformLineageAssetRef;
}) {
  const to =
    asset.kind === "datatable"
      ? `/projects/${projectId}/tables/${asset.id}`
      : `/projects/${projectId}`;
  return (
    <Link
      to={to}
      className="text-foreground inline-flex max-w-full items-center gap-1 rounded border px-2 py-1 text-xs hover:underline"
    >
      <DataTableLogo className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{asset.name}</span>
    </Link>
  );
}

function formatDate(value: string): string {
  return new Date(value).toLocaleString(getActiveLocale());
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}
