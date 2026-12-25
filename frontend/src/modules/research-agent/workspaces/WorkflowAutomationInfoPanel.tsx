import { useEffect, useMemo, useState } from "react";
import {
  IconAlertTriangle,
  IconGitBranch,
  IconLoader2,
} from "@tabler/icons-react";

import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import {
  getManagedPipelineDefinition,
  getManagedPipelineGraph,
  listManagedPipelineRuns,
  listFunctionsForDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineGraph,
  type ManagedPipelineRunRead,
  type FunctionRead,
} from "@/modules/pipelines/api";
import {
  noneWhenRefused,
  pipelineLoadError,
} from "@/modules/pipelines/pipelineReadAccess";
import {
  sourceChain,
  summarizeAutomation,
} from "./WorkflowAutomationInfoModel";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function WorkflowAutomationInfoPanel({
  definitionId,
}: {
  definitionId: string | undefined;
}) {
  const { t: i18nT } = useI18n();
  const [definition, setDefinition] =
    useState<ManagedPipelineDefinition | null>(null);
  const [graph, setGraph] = useState<ManagedPipelineGraph | null>(null);
  const [functions, setFunctions] = useState<FunctionRead[]>([]);
  const [runs, setRuns] = useState<ManagedPipelineRunRead[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!definitionId) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setLoading(true);
      setError(null);
    });
    Promise.all([
      getManagedPipelineDefinition(definitionId),
      getManagedPipelineGraph(definitionId, { view: "full" }),
      noneWhenRefused(listFunctionsForDefinition(definitionId)),
      listManagedPipelineRuns({ definitionId, limit: 3 }),
    ])
      .then(([definitionRow, graphRow, functionRows, runRows]) => {
        if (cancelled) return;
        setDefinition(definitionRow);
        setGraph(graphRow);
        setFunctions(functionRows);
        setRuns(runRows);
      })
      .catch((exc) => {
        if (!cancelled) setError(pipelineLoadError(exc));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [definitionId]);

  const summary = useMemo(
    () =>
      definition ? summarizeAutomation(definition, functions, runs) : null,
    [definition, functions, runs],
  );
  const chain = useMemo(
    () => (definition ? sourceChain(definition, graph) : []),
    [definition, graph],
  );

  return (
    <AssetInfoSection
      title={i18nT("Pipeline profile")}
      className="xl:col-span-2"
    >
      {loading && !definition ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nT("Loading pipeline…")}
        </div>
      ) : error ? (
        <div className="flex items-center gap-2 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          <IconAlertTriangle className="h-4 w-4" />
          {error}
        </div>
      ) : summary ? (
        <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(18rem,24rem)]">
          <div className="min-w-0 space-y-3">
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {summary.facts.map((fact) => (
                <div
                  key={i18nT(fact.label)}
                  className="rounded border border-border bg-background p-2"
                >
                  <div className="text-caption text-muted-foreground">
                    {i18nT(fact.label)}
                  </div>
                  <div className="mt-1 truncate text-sm font-medium text-foreground">
                    {fact.value}
                  </div>
                </div>
              ))}
            </div>
            <div className="rounded border border-border bg-background p-3">
              <div className="mb-2 flex items-center gap-2 text-xs font-medium text-foreground">
                <IconGitBranch className="h-3.5 w-3.5" />
                {i18nT("Source chain")}
              </div>
              <ol className="space-y-1.5 text-xs">
                {chain.map((item, index) => (
                  <li key={`${index}-${item}`} className="flex gap-2">
                    <span className="mt-0.5 h-4 w-4 shrink-0 rounded-full border border-border text-center text-caption leading-4 text-muted-foreground">
                      {index + 1}
                    </span>
                    <span className="min-w-0 text-foreground">{item}</span>
                  </li>
                ))}
              </ol>
            </div>
          </div>
          <div className="min-w-0 rounded border border-border bg-background p-3 text-xs">
            <div className="mb-2 font-medium text-foreground">
              {i18nT("Governance")}
            </div>
            <div className="space-y-1.5">
              <InfoRow label={defineSourceText("Source boundary")} value={summary.sourceBoundary} />
              <InfoRow label={defineSourceText("Code boundary")} value={summary.codeBoundary} />
              <InfoRow label={defineSourceText("Writeback")} value={summary.writebackBoundary} />
              <InfoRow label={defineSourceText("Package access")} value={summary.packageAccess} />
              <InfoRow label={defineSourceText("Latest run")} value={summary.latestRun} />
            </div>
          </div>
        </div>
      ) : (
        <div className="text-sm text-muted-foreground">
          {i18nT("Pipeline details are unavailable.")}
        </div>
      )}
    </AssetInfoSection>
  );
}

function InfoRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[7.5rem_minmax(0,1fr)] gap-2">
      <div className="text-muted-foreground">{label}</div>
      <div className="min-w-0 text-foreground">{value}</div>
    </div>
  );
}
