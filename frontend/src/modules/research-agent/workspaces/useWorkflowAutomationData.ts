import { useCallback, useEffect, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { useSurfaceActive } from "@/components/ui/surface-activity";

import {
  getManagedPipelineDefinition,
  getManagedPipelineGraph,
  getManagedPipelineRun,
  listAdminConnectors,
  listFunctionsForDefinition,
  listManagedPipelineNodeTypes,
  listManagedPipelineRuns,
  type AdminConnector,
  type FunctionRead,
  type ManagedPipelineDefinition,
  type ManagedPipelineGraph,
  type ManagedPipelineNodeTypeDefinition,
  type ManagedPipelineRunRead,
} from "@/modules/pipelines/api";
import {
  noneWhenRefused,
  pipelineLoadError,
} from "@/modules/pipelines/pipelineReadAccess";
import { defineSourceText } from "@/lib/i18n";
import {
  listConversationAssets,
  type AgentProjectAsset,
} from "../conversationAssetsApi";
import {
  fetchProjectTransforms,
  type TransformSummary,
} from "@/modules/transforms/api";

function sameRunRevision(a: ManagedPipelineRunRead, b: ManagedPipelineRunRead) {
  const revision = (run: ManagedPipelineRunRead) =>
    JSON.stringify([
      run.updated_at,
      run.nodes.map((node) => [node.id, node.updated_at, node.status]).sort(),
    ]);
  return revision(a) === revision(b);
}

function withoutDetails(run: ManagedPipelineRunRead): ManagedPipelineRunRead {
  return {
    ...run,
    details_loaded: false,
    service_identity: null,
    input_fingerprints: {},
    output_assets: [],
    aggregate_counts: {},
    terminal_error_summary: null,
    nodes: run.nodes.map((node) => ({
      ...node,
      input_fingerprints: {},
      output_assets: [],
      counts: {},
      error_samples: [],
      skipped_reason: null,
    })),
  };
}

export function useWorkflowAutomationData({
  definitionId,
  conversationId,
  environmentId,
  pushSnapshot,
}: {
  definitionId: string | null;
  conversationId?: string | null;
  environmentId: string | null;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}) {
  const [definition, setDefinition] =
    useState<ManagedPipelineDefinition | null>(null);
  const [graph, setGraph] = useState<ManagedPipelineGraph | null>(null);
  const [functions, setFunctions] = useState<FunctionRead[]>([]);
  const [connectors, setConnectors] = useState<AdminConnector[]>([]);
  const [transforms, setTransforms] = useState<TransformSummary[]>([]);
  const [nodeTypes, setNodeTypes] = useState<
    ManagedPipelineNodeTypeDefinition[]
  >([]);
  const [contextAssets, setContextAssets] = useState<AgentProjectAsset[]>([]);
  const [runs, setRuns] = useState<ManagedPipelineRunRead[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [runRefresh, setRunRefresh] = useState(0);
  const sequence = useRef(0);
  const loadedScope = useRef<string | null>(null);
  const snapshot = useRef(pushSnapshot);
  useEffect(() => {
    snapshot.current = pushSnapshot;
  }, [pushSnapshot]);

  const acceptRuns = useCallback((incoming: ManagedPipelineRunRead[]) => {
    setRuns((previous) =>
      incoming.map((run) => {
        const saved = previous.find((item) => item.id === run.id);
        if (!saved || saved.details_loaded === false) return run;
        if (
          sameRunRevision(saved, run) &&
          !run.nodes.some((node) => node.content_withheld_reason) &&
          !saved.nodes.some((node) => node.content_withheld_reason)
        ) return saved;
        const withheld = run.nodes.some((node) => node.content_withheld_reason);
        const savedNodes = new Map(saved.nodes.map((node) => [node.id, node]));
        return {
          ...run,
          details_loaded: true,
          service_identity: withheld ? null : saved.service_identity,
          input_fingerprints: withheld ? {} : saved.input_fingerprints,
          output_assets: withheld ? [] : saved.output_assets,
          aggregate_counts: withheld ? {} : saved.aggregate_counts,
          terminal_error_summary: withheld ? null : saved.terminal_error_summary,
          nodes: run.nodes.map((node) => {
            const previous = savedNodes.get(node.id);
            if (!previous || node.content_withheld_reason) return node;
            return {
              ...node,
              input_fingerprints: previous.input_fingerprints,
              output_assets: previous.output_assets,
              counts: previous.counts,
              error_samples: previous.error_samples,
              skipped_reason: previous.skipped_reason,
            };
          }),
        };
      }),
    );
    setRunRefresh((value) => value + 1);
  }, []);

  const load = useCallback(async () => {
    if (!definitionId) return;
    const request = ++sequence.current;
    const scope = JSON.stringify([definitionId, conversationId, environmentId]);
    if (loadedScope.current !== scope) {
      loadedScope.current = scope;
      setDefinition(null);
      setGraph(null);
      setRuns([]);
      setFunctions([]);
      setConnectors([]);
      setTransforms([]);
      setNodeTypes([]);
      setContextAssets([]);
    }
    setLoading(true);
    setError(null);
    try {
      const definitionRow = await getManagedPipelineDefinition(definitionId);
      if (sequence.current !== request) return;
      const [
        graphRow,
        functionRows,
        connectorRows,
        typeRows,
        assetRows,
        runRows,
        transformRows,
      ] = await Promise.all([
        getManagedPipelineGraph(definitionId),
        // Function source and the tenant's connectors each need a tenant
        // capability the pipeline itself does not; without it the pipeline
        // still opens, showing neither.
        noneWhenRefused(listFunctionsForDefinition(definitionId)),
        noneWhenRefused(listAdminConnectors()),
        listManagedPipelineNodeTypes(),
        conversationId
          ? listConversationAssets(conversationId)
          : Promise.resolve([]),
        listManagedPipelineRuns({
          definitionId,
          limit: 50,
          includeDetails: false,
        }),
        fetchProjectTransforms(definitionRow.project_id, {
          includeSource: true,
          limit: 500,
        }),
      ]);
      if (sequence.current !== request) return;
      setDefinition(definitionRow);
      setGraph(graphRow);
      setFunctions(functionRows);
      setConnectors(
        connectorRows.filter(
          (row) => row.project_id === definitionRow.project_id,
        ),
      );
      setTransforms(transformRows);
      setNodeTypes(typeRows);
      setContextAssets(assetRows);
      acceptRuns(runRows);
      snapshot.current?.({
        workspace_id: definitionRow.id,
        name: definitionRow.name,
        triggers_enabled: definitionRow.triggers_enabled,
        version: definitionRow.active_version,
        nodes: definitionRow.nodes.map(
          ({ node_key, node_type, display_name, enabled }) => ({
            node_key,
            node_type,
            display_name,
            enabled,
          }),
        ),
        triggers: definitionRow.triggers.map(
          ({ trigger_key, trigger_type, enabled }) => ({
            trigger_key,
            trigger_type,
            enabled,
          }),
        ),
      });
    } catch (exc) {
      if (sequence.current === request) setError(pipelineLoadError(exc));
    } finally {
      if (sequence.current === request) setLoading(false);
    }
  }, [acceptRuns, conversationId, definitionId, environmentId]);

  useEffect(
    () => () => {
      sequence.current += 1;
    },
    [load],
  );

  return {
    definition,
    setDefinition,
    graph,
    functions,
    setFunctions,
    connectors,
    setConnectors,
    transforms,
    setTransforms,
    nodeTypes,
    contextAssets,
    runs,
    setRuns,
    loading,
    error,
    load,
    acceptRuns,
    runRefresh,
  };
}

export function useWorkflowRunDetails({
  definitionId,
  runId,
  environmentId,
  includeHistory,
  refresh,
  setRuns,
}: {
  definitionId: string | null;
  runId: string | null;
  environmentId: string | null;
  includeHistory: boolean;
  refresh: number;
  setRuns: Dispatch<SetStateAction<ManagedPipelineRunRead[]>>;
}) {
  const surfaceActive = useSurfaceActive();
  const selectedRunId = includeHistory ? null : runId;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => {
    generation.current += 1;
    pending.current = null;
    const scope = generation.current;
    queueMicrotask(() => {
      if (!surfaceActive) setRuns((previous) => previous.map(withoutDetails));
      if (scope === generation.current) {
        setLoading(false);
        setError(null);
      }
    });
    return () => {
      generation.current += 1;
      pending.current?.abort();
    };
  }, [definitionId, environmentId, includeHistory, selectedRunId, setRuns, surfaceActive]);

  useEffect(() => {
    if (!surfaceActive || !definitionId || (!includeHistory && !selectedRunId) || pending.current) return;
    const request = new AbortController();
    const scope = generation.current;
    pending.current = request;
    queueMicrotask(() => {
      if (scope === generation.current) setLoading(true);
    });
    const read = includeHistory
      ? listManagedPipelineRuns({ definitionId, limit: 50 }, request.signal)
      : getManagedPipelineRun(selectedRunId!, request.signal).then((run) => [run]);
    void read
      .then((details) => {
        if (scope !== generation.current) return;
        setError(null);
        setRuns((previous) => {
          const current = new Map(previous.map((run) => [run.id, run]));
          const admitted = details.map((run) => {
            const latest = current.get(run.id);
            return latest && (
              !sameRunRevision(latest, run) ||
              latest.nodes.some((node) => node.content_withheld_reason)
            ) ? latest : run;
          });
          return includeHistory
            ? admitted
            : previous.map(
                (run) => admitted.find((item) => item.id === run.id) ?? run,
              );
        });
      })
      .catch((exc: unknown) => {
        if (scope !== generation.current) return;
        setRuns((previous) =>
          previous.map((run) =>
            includeHistory || run.id === selectedRunId ? withoutDetails(run) : run,
          ),
        );
        setError(
          exc instanceof Error
            ? exc.message
            : defineSourceText("Failed to load pipeline"),
        );
      })
      .finally(() => {
        if (pending.current === request) pending.current = null;
        if (scope === generation.current) setLoading(false);
      });
  }, [definitionId, environmentId, includeHistory, refresh, selectedRunId, setRuns, surfaceActive]);
  return { loading, error };
}
