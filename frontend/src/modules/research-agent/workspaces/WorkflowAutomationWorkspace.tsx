import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MutableRefObject } from "react";
import {
  IconCode,
  IconFlask2,
  IconGitBranch,
  IconHistory,
  IconHierarchy2,
  IconLoader2,
  IconPlayerPlay,
  IconPlug,
  IconPlus,
  IconRefresh,
  IconSquare,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";

import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { ApprovalsToolbarButton } from "@/modules/approvals/ApprovalsToolbarButton";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  startManagedPipelineRun,
  cancelManagedPipelineRun,
  pipelineNodeToSpec,
  updateFunctionSource,
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
  type ManagedPipelineRunRead,
  type ManagedPipelineNodeTypeDefinition,
  type FunctionRead,
} from "@/modules/pipelines/api";
import { nodeTypeDefinitionForNode } from "@/modules/pipelines/pipelineDetailHelpers";
import { WorkflowRunWithInputs } from "./WorkflowRunWithInputs";
import { WorkflowTriggersToggle } from "./WorkflowTriggersToggle";
import { WorkflowOutputFolder } from "./WorkflowOutputFolder";
import { WorkflowViewedRunBanner } from "./WorkflowViewedRunBanner";
import { WorkflowRunHistoryView } from "./WorkflowRunHistoryView";
import { useWorkflowRunDeepLink } from "./useWorkflowRunDeepLink";
import { triggerInputForms } from "./workflowTriggerInputs";
import { PipelineNodeInspectorRouter } from "@/modules/pipelines/PipelineNodeInspectorRouter";
import {
  ConnectorTypeLibraryDialog,
  OutputTypeLibraryDialog,
  TransformTypeLibraryDialog,
} from "@/modules/pipelines/PipelineNodeLibraryDialogs";
import {
  addPipelineCanvasEdge,
  appendPipelineRegistryNode,
  removePipelineCanvasEdge,
  removePipelineNodeAndEdges,
} from "@/modules/pipelines/pipelineDefinitionMutations";
import type { PipelineCanvasPosition } from "@/modules/pipelines/PipelineCanvas";
import { dependentNodeKeys } from "@/modules/pipelines/managedPipelineDefinitionsApi";
import { displayRunNodesByKey } from "@/modules/pipelines/pipelineRunNodeSelection";

import { WorkflowAutomationCanvas } from "./WorkflowAutomationCanvas";
import { WorkflowAutomationLoadingSkeleton } from "./WorkflowAutomationLoadingSkeleton";
import { useWorkflowAutomationManualBuilder } from "./WorkflowAutomationManualBuilder";
import { FunctionEditor } from "./FunctionEditor";
import {
  hasLiveRunInFlight,
  newestActiveRun,
  workflowIdFrom,
} from "./WorkflowAutomationWorkspaceModel";
import { WorkflowAutomationRunStatus } from "./WorkflowAutomationRunStatus";
import { WorkflowTriggerConfiguration } from "./WorkflowTriggerConfiguration";
import { WorkflowAutomationTestsPanel } from "./WorkflowAutomationTestsPanel";
import {
  useWorkflowAutomationData,
  useWorkflowRunDetails,
} from "./useWorkflowAutomationData";
import { useManagedPipelineRunPolling } from "./useManagedPipelineRunPolling";
import { useWorkflowTriggerCanvasMutations } from "./useWorkflowTriggerCanvasMutations";
import type { WorkspaceCommandHandler } from "../workspaceCommandTypes";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";

interface WorkflowAutomationWorkspaceProps {
  initialData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  refreshRef?: MutableRefObject<(() => void) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
  conversationId?: string | null;
}

const EDIT_LOCKED_MESSAGE = defineText(
  "Structural editing is locked while a live run is in progress",
);

export function WorkflowAutomationWorkspace({
  initialData,
  commandRef,
  contextRef,
  refreshRef,
  pushSnapshot,
  conversationId,
}: WorkflowAutomationWorkspaceProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const { activeEnvironment } = useProjectBranch();
  const [definitionId, setDefinitionId] = useState(() =>
    workflowIdFrom(initialData),
  );
  const {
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
  } = useWorkflowAutomationData({
    definitionId,
    conversationId,
    environmentId: activeEnvironment?.id ?? null,
    pushSnapshot,
  });
  const [selectedNodeKey, setSelectedNodeKey] = useState<string | null>(null);
  const [selectedTrigger, setSelectedTrigger] =
    useState<ManagedPipelineDefinition["triggers"][number] | null>(null);
  const [mainView, setMainView] = useState<
    "canvas" | "history" | "code" | "tests"
  >("canvas");
  /** Run picked from History: the canvas paints ITS node statuses until the
   * operator returns to live. */
  const [viewRunId, setViewRunId] = useState<string | null>(null);
  useWorkflowRunDeepLink(definitionId, setMainView, setViewRunId);
  const [runningScenarioId, setRunningScenarioId] = useState<string | null>(
    null,
  );
  const [savingTests, setSavingTests] = useState(false);
  const [addConnectorOpen, setAddConnectorOpen] = useState(false);
  const [addTransformOpen, setAddTransformOpen] = useState(false);
  const [addOutputOpen, setAddOutputOpen] = useState(false);
  const [pendingNodePosition, setPendingNodePosition] =
    useState<PipelineCanvasPosition | null>(null);
  const [deletingStepKey, setDeletingStepKey] = useState<string | null>(null);
  const [functionSourceDrafts, setFunctionSourceDrafts] = useState<
    Record<string, string>
  >({});
  const [running, setRunning] = useState(false);
  const [cancellingRun, setCancellingRun] = useState(false);
  const reloadSeq = useRef(0);

  useEffect(() => {
    const next = workflowIdFrom(initialData);
    if (next && next !== definitionId) {
      queueMicrotask(() => {
        setDefinitionId(next);
        setSelectedNodeKey(null);
      });
    }
  }, [definitionId, initialData]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = (command: Record<string, unknown>) => {
      const next = workflowIdFrom(command);
      if (next && next !== definitionId) {
        setDefinitionId(next);
        setSelectedNodeKey(null);
        return;
      }
      reloadSeq.current += 1;
      void load();
    };
    return () => {
      commandRef.current = null;
    };
  }, [commandRef, definitionId, load]);

  useEffect(() => {
    if (!refreshRef) return;
    refreshRef.current = () => {
      void load();
    };
    return () => {
      refreshRef.current = null;
    };
  }, [load, refreshRef]);

  useEffect(() => {
    if (!contextRef) return;
    contextRef.current = () => ({
      workspace_id: definitionId,
      workflow_id: definitionId,
      definition_id: definitionId,
      selected_node_key: selectedNodeKey,
      node_count: definition?.nodes.length ?? 0,
      trigger_count: definition?.triggers.length ?? 0,
      build_context_assets: contextAssets.map((asset) => ({
        asset_kind: asset.asset_kind,
        asset_id: asset.asset_id,
        display_name: asset.display_name,
        summary: asset.summary,
      })),
    });
    return () => {
      contextRef.current = null;
    };
  }, [contextAssets, contextRef, definition, definitionId, selectedNodeKey]);

  const functionById = useMemo(() => {
    return new Map(
      functions.map((functionAsset) => [functionAsset.id, functionAsset]),
    );
  }, [functions]);

  const graphNodesByKey = useMemo(() => {
    return new Map((graph?.nodes ?? []).map((node) => [node.node_key, node]));
  }, [graph]);

  const connectorsById = useMemo(() => {
    return new Map(connectors.map((connector) => [connector.id, connector]));
  }, [connectors]);

  const connectorNodeTypes = useMemo(
    () => nodeTypes.filter((nodeType) => nodeType.category === "connector"),
    [nodeTypes],
  );
  const outputNodeTypes = useMemo(
    () => nodeTypes.filter((nodeType) => nodeType.category === "output"),
    [nodeTypes],
  );
  const transformNodeTypes = useMemo(
    () =>
      nodeTypes.filter(
        (nodeType) =>
          nodeType.category === "transform" ||
          nodeType.category === "function" ||
          nodeType.category === "agent",
      ),
    [nodeTypes],
  );

  const selectedNode = useMemo(() => {
    if (!definition || !selectedNodeKey) return null;
    return (
      definition.nodes.find((node) => node.node_key === selectedNodeKey) ?? null
    );
  }, [definition, selectedNodeKey]);

  const selectedFunction = useMemo(() => {
    const raw = selectedNode?.config?.function_id;
    return typeof raw === "string" ? (functionById.get(raw) ?? null) : null;
  }, [functionById, selectedNode]);
  const selectedFunctionSource = selectedFunction
    ? (functionSourceDrafts[selectedFunction.id] ??
      selectedFunction.source_code)
    : "";
  const selectedNodeTypeDefinition = useMemo(() => {
    if (!selectedNode) return null;
    return nodeTypeDefinitionForNode({
      node: selectedNode,
      nodeTypes,
      connectors,
      transforms,
    });
  }, [connectors, nodeTypes, selectedNode, transforms]);
  const triggerInputs = useMemo(
    () =>
      definition
        ? triggerInputForms(definition.triggers, definition.nodes, (node) =>
            nodeTypeDefinitionForNode({
              node,
              nodeTypes,
              connectors,
              transforms,
            }),
          )
        : [],
    [connectors, definition, nodeTypes, transforms],
  );
  const viewedRun = useMemo(
    () =>
      viewRunId ? (runs.find((run) => run.id === viewRunId) ?? null) : null,
    [runs, viewRunId],
  );
  const latestRun = runs[0] ?? null;
  const activeRun = useMemo(() => newestActiveRun(runs), [runs]);
  const displayedRun = viewedRun ?? activeRun ?? latestRun;
  const latestRunNodesByKey = useMemo(
    () => displayRunNodesByKey(displayedRun ? [displayedRun] : []),
    [displayedRun],
  );
  const activeRunId = activeRun?.id ?? null;
  const activeRunStatus = activeRun?.status ?? null;
  const latestRunIsActive = activeRun !== null;
  // A Live (non-branch) run in flight locks structural editing: the graph
  // that is executing must be the graph the operator is looking at.
  const liveRunInFlight = useMemo(() => hasLiveRunInFlight(runs), [runs]);
  const manualBuilder = useWorkflowAutomationManualBuilder({
    definition,
    graphNodesByKey,
    nodeTypes,
    setConnectors,
    setTransforms,
    setDefinition,
    setSelectedNodeKey,
    reload: () => void load(),
  });

  useManagedPipelineRunPolling({
    definitionId,
    triggersEnabled: definition?.triggers_enabled ?? false,
    latestRunId: activeRunId,
    latestRunStatus: activeRunStatus,
    onRuns: acceptRuns,
  });

  const { loading: loadingRunDetails, error: runDetailsError } =
    useWorkflowRunDetails({
      definitionId,
      runId: displayedRun?.id ?? null,
      environmentId: activeEnvironment?.id ?? null,
      includeHistory: mainView === "tests" || mainView === "history",
      refresh: runRefresh,
      setRuns,
    });

  async function startWorkflowRun(
    options: {
      targetNodeKeys?: string[];
      startNodeKeys?: string[];
      includeDownstream?: boolean;
    } = {},
  ): Promise<ManagedPipelineRunRead | null> {
    if (!definitionId) return null;
    const targetNodeKeys = options.targetNodeKeys ?? [];
    const startNodeKeys = options.startNodeKeys ?? [];
    const manualTrigger = definition?.triggers.find(
      (trigger) => trigger.trigger_type === "manual" && trigger.enabled,
    );
    setRunning(true);
    try {
      const environment = activeEnvironment;
      const run = await startManagedPipelineRun(definitionId, {
        ...(manualTrigger ? { trigger_key: manualTrigger.trigger_key } : {}),
        ...(targetNodeKeys.length > 0
          ? { target_node_keys: targetNodeKeys }
          : {}),
        ...(startNodeKeys.length > 0 ? { start_node_keys: startNodeKeys } : {}),
        ...(options.includeDownstream ? { include_downstream: true } : {}),
      });
      toast.success(
        environment
          ? i18nT("Pipeline started in {value0}", {
              value0: environment.name,
            })
          : targetNodeKeys.length > 0 || startNodeKeys.length > 0
            ? i18nT("Pipeline step run started")
            : i18nT("Pipeline run started"),
      );
      setRuns((current) => [run, ...current].slice(0, 50));
      return run;
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to start run"),
      );
      return null;
    } finally {
      setRunning(false);
    }
  }

  async function runWorkflow() {
    await startWorkflowRun();
  }

  async function runTestScenario(
    scenario: ManagedPipelineDefinition["test_scenarios"][number],
  ) {
    if (!definitionId) return;
    setRunningScenarioId(scenario.id);
    try {
      const run = await startManagedPipelineRun(definitionId, {
        test_case_id: scenario.id,
      });
      setRuns((current) => [run, ...current].slice(0, 50));
      toast.success(i18nT("Test started: {value0}", { value0: scenario.name }));
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to start test"),
      );
    } finally {
      setRunningScenarioId(null);
    }
  }

  async function saveTestScenarios(
    scenarios: ManagedPipelineDefinition["test_scenarios"],
  ) {
    if (!definitionId) return;
    setSavingTests(true);
    try {
      const updated = await updateManagedPipelineDefinition(definitionId, {
        test_scenarios: scenarios,
      });
      setDefinition(updated);
      toast.success(i18nT("Test cases saved"));
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to save test cases"),
      );
      throw exc;
    } finally {
      setSavingTests(false);
    }
  }

  async function runNode(node: ManagedPipelineNodeRead) {
    // ONLY this node: upstream inputs come from their latest outputs.
    if (!node.enabled) {
      toast.error(i18nT("Enable this node before running it."));
      return;
    }
    setSelectedNodeKey(node.node_key);
    await startWorkflowRun({ startNodeKeys: [node.node_key] });
  }

  async function runFromNode(node: ManagedPipelineNodeRead) {
    // This node and everything downstream; upstream reused.
    if (!node.enabled) {
      toast.error(i18nT("Enable this node before running it."));
      return;
    }
    setSelectedNodeKey(node.node_key);
    await startWorkflowRun({
      startNodeKeys: [node.node_key],
      includeDownstream: true,
    });
  }

  async function cancelLatestRun() {
    if (!activeRun) return;
    setCancellingRun(true);
    try {
      await cancelManagedPipelineRun(activeRun.id);
      toast.success(i18nT("Cancel requested"));
      void load();
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to cancel run"),
      );
    } finally {
      setCancellingRun(false);
    }
  }

  const { connectTriggerNode, disconnectTriggerNode, moveTriggerNode } =
    useWorkflowTriggerCanvasMutations({
      definition,
      definitionId,
      onDefinitionUpdated: setDefinition,
    });

  const moveNode = useCallback(
    (nodeKey: string, position: { x: number; y: number }) => {
      if (!definitionId || !definition) return;
      if (moveTriggerNode(nodeKey, position)) return;
      const nodes = definition.nodes.map((node) => {
        const spec = pipelineNodeToSpec(node);
        if (node.node_key !== nodeKey) return spec;
        return {
          ...spec,
          position: {
            ...(spec.position ?? {}),
            x: Math.round(position.x),
            y: Math.round(position.y),
          },
        };
      });
      void updateManagedPipelineDefinition(definitionId, {
        nodes,
        triggers: definition.triggers.map((trigger) => ({
          trigger_key: trigger.trigger_key,
          trigger_type: trigger.trigger_type,
          display_name: trigger.display_name,
          config: trigger.config,
          enabled: trigger.enabled,
        })),
      })
        .then((updated) => setDefinition(updated))
        .catch((exc) =>
          toast.error(
            exc instanceof Error
              ? exc.message
              : i18nT("Failed to save canvas position"),
          ),
        );
    },
    [definition, definitionId, i18nT, moveTriggerNode, setDefinition],
  );

  const autoLayout = useCallback(() => {
    if (!definitionId || !definition) return;
    void updateManagedPipelineDefinition(definitionId, {
      nodes: definition.nodes.map((node) => ({
        ...pipelineNodeToSpec(node),
        position: {},
      })),
      triggers: definition.triggers.map((trigger) => ({
        trigger_key: trigger.trigger_key,
        trigger_type: trigger.trigger_type,
        display_name: trigger.display_name,
        config: trigger.config,
        enabled: trigger.enabled,
      })),
    })
      .then((updated) => {
        setDefinition(updated);
        toast.success(i18nT("Canvas arranged by workflow dependencies"));
      })
      .catch((exc) =>
        toast.error(
          exc instanceof Error
            ? exc.message
            : i18nT("Failed to arrange canvas"),
        ),
      );
  }, [definition, definitionId, i18nT, setDefinition]);

  async function addNodeType(nodeType: ManagedPipelineNodeTypeDefinition) {
    if (!definitionId || !definition) return;
    try {
      const updated = await updateManagedPipelineDefinition(definitionId, {
        nodes: appendPipelineRegistryNode(definition, nodeType, {
          position: pendingNodePosition,
        }),
      });
      setDefinition(updated);
      setAddConnectorOpen(false);
      setAddTransformOpen(false);
      setAddOutputOpen(false);
      setPendingNodePosition(null);
      toast.success(i18nT("{value0} node added", { value0: nodeType.label }));
      void load();
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to add node"),
      );
    }
  }

  const openAddConnector = useCallback(
    (position?: PipelineCanvasPosition | null) => {
      setPendingNodePosition(position ?? null);
      setAddConnectorOpen(true);
    },
    [],
  );

  const openAddOutput = useCallback(
    (position?: PipelineCanvasPosition | null) => {
      setPendingNodePosition(position ?? null);
      setAddOutputOpen(true);
    },
    [],
  );

  const openAddTransform = useCallback(
    (position?: PipelineCanvasPosition | null) => {
      setPendingNodePosition(position ?? null);
      setAddTransformOpen(true);
    },
    [],
  );

  const connectNodes = useCallback(
    (sourceNodeKey: string, targetNodeKey: string) => {
      if (!definitionId || !definition) return;
      if (connectTriggerNode(sourceNodeKey, targetNodeKey)) return;
      let nodes;
      try {
        nodes = addPipelineCanvasEdge(
          definition,
          sourceNodeKey,
          targetNodeKey,
          {
            nodeTypes,
          },
        );
      } catch (exc) {
        toast.error(
          exc instanceof Error ? exc.message : i18nT("Failed to draw edge"),
        );
        return;
      }
      void updateManagedPipelineDefinition(definitionId, { nodes })
        .then((updated) => {
          setDefinition(updated);
          void load();
        })
        .catch((exc) =>
          toast.error(
            exc instanceof Error ? exc.message : i18nT("Failed to save edge"),
          ),
        );
    },
    [
      connectTriggerNode,
      definition,
      definitionId,
      i18nT,
      load,
      nodeTypes,
      setDefinition,
    ],
  );

  const disconnectNodes = useCallback(
    (sourceNodeKey: string, targetNodeKey: string) => {
      if (!definitionId || !definition) return;
      if (disconnectTriggerNode(sourceNodeKey, targetNodeKey)) return;
      let nodes;
      try {
        nodes = removePipelineCanvasEdge(
          definition,
          sourceNodeKey,
          targetNodeKey,
        );
      } catch (exc) {
        toast.error(
          exc instanceof Error ? exc.message : i18nT("Failed to remove edge"),
        );
        return;
      }
      void updateManagedPipelineDefinition(definitionId, { nodes })
        .then((updated) => {
          setDefinition(updated);
          void load();
        })
        .catch((exc) =>
          toast.error(
            exc instanceof Error ? exc.message : i18nT("Failed to remove edge"),
          ),
        );
    },
    [
      definition,
      definitionId,
      disconnectTriggerNode,
      i18nT,
      load,
      setDefinition,
    ],
  );

  async function deleteNode(node: ManagedPipelineNodeRead) {
    if (!definitionId || !definition) return;
    if (liveRunInFlight) {
      toast.error(i18nT(EDIT_LOCKED_MESSAGE));
      return;
    }
    const dependents = dependentNodeKeys(definition, node.node_key);
    const ok = await confirm({
      title: i18nT("Delete pipeline step"),
      description:
        dependents.length > 0
          ? defineText(
              "This removes the step and its {value0} downstream edge{value1} from this pipeline. Prior run history is kept.",
              {
                value0: dependents.length,
                value1: dependents.length === 1 ? "" : "s",
              },
            )
          : defineText(
              "This removes the step from this pipeline. Prior run history is kept.",
            ),
      confirmLabel: i18nT("Delete step"),
      variant: "destructive",
      requireText: node.display_name || node.node_key,
    });
    if (!ok) return;

    setDeletingStepKey(node.node_key);
    try {
      const updated = await updateManagedPipelineDefinition(definitionId, {
        nodes: removePipelineNodeAndEdges(definition, node.node_key),
      });
      setDefinition(updated);
      setSelectedNodeKey(null);
      toast.success(i18nT("Pipeline step deleted"));
      void load();
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to delete step"),
      );
    } finally {
      setDeletingStepKey(null);
    }
  }

  async function saveFunctionSource(
    functionId: string,
    sourceCode: string,
  ): Promise<FunctionRead | null> {
    try {
      const updated = await updateFunctionSource(functionId, sourceCode);
      setFunctions((current) =>
        current.map((functionAsset) =>
          functionAsset.id === updated.id ? updated : functionAsset,
        ),
      );
      setFunctionSourceDrafts((current) => ({
        ...current,
        [updated.id]: updated.source_code,
      }));
      toast.success(i18nT("Source saved"));
      void load();
      return updated;
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to save source"),
      );
      return null;
    }
  }

  if (!definitionId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("Open a pipeline to build it here.")}
      </div>
    );
  }

  if (error && !definition) {
    // Nothing loaded, so no control here could act on anything.
    return (
      <div className="flex h-full min-h-0 flex-col gap-3 bg-background p-3">
        <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 w-fit gap-1 px-2 text-xs"
          disabled={loading}
          onClick={() => void load()}
        >
          <IconRefresh className="h-3.5 w-3.5" /> {i18nT("Try again")}
        </Button>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <div className="flex min-h-12 items-center gap-2 border-b border-border px-3">
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-foreground">
            {definition?.name ?? i18nT("Pipeline")}
          </div>
          <div className="truncate text-caption text-muted-foreground">
            {definition
              ? i18nT(
                  "{triggerStatus} · v{version} · {nodeCount, plural, one {# node} other {# nodes}}",
                  {
                    triggerStatus: definition.triggers_enabled
                      ? i18nT("triggers on")
                      : i18nT("triggers paused"),
                    version: definition.active_version,
                    nodeCount: definition.nodes.length,
                  },
                )
              : i18nT("Loading pipeline")}
          </div>
        </div>
        <CompactIconButton
          label={defineSourceText("Refresh pipeline")}
          onClick={() => void load()}
          disabled={loading}
        >
          {loading ? (
            <IconLoader2 className="h-4 w-4 animate-spin" />
          ) : (
            <IconRefresh className="h-4 w-4" />
          )}
        </CompactIconButton>
        <span className="mx-0.5 h-5 w-px bg-border" aria-hidden />
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 gap-1 px-2 text-xs"
          disabled={liveRunInFlight}
          title={liveRunInFlight ? i18nT(EDIT_LOCKED_MESSAGE) : undefined}
          onClick={() => {
            setMainView("canvas");
            openAddTransform(null);
          }}
        >
          <IconPlus className="h-3.5 w-3.5" /> {i18nRich("Add step")}
        </Button>
        <CompactIconButton
          label={
            liveRunInFlight
              ? i18nT(EDIT_LOCKED_MESSAGE)
              : defineSourceText("Add connector")
          }
          disabled={liveRunInFlight}
          onClick={() => {
            setMainView("canvas");
            openAddConnector(null);
          }}
        >
          <IconPlug className="h-4 w-4" />
        </CompactIconButton>
        <span className="mx-0.5 h-5 w-px bg-border" aria-hidden />
        <CompactIconButton
          label={defineSourceText("Canvas")}
          variant={mainView === "canvas" ? "secondary" : "ghost"}
          onClick={() => setMainView("canvas")}
        >
          <IconGitBranch className="h-4 w-4" />
        </CompactIconButton>
        <CompactIconButton
          label={defineSourceText("Arrange canvas")}
          tooltip={defineSourceText(
            "Arrange branches and joins from workflow dependencies",
          )}
          onClick={() => autoLayout()}
          disabled={!definition?.nodes.length}
        >
          <IconHierarchy2 className="h-4 w-4" />
        </CompactIconButton>
        <CompactIconButton
          label={defineSourceText("History")}
          variant={mainView === "history" ? "secondary" : "ghost"}
          onClick={() => setMainView("history")}
        >
          <IconHistory className="h-4 w-4" />
        </CompactIconButton>
        <CompactIconButton
          label={defineSourceText("Test cases")}
          variant={mainView === "tests" ? "secondary" : "ghost"}
          onClick={() => setMainView("tests")}
        >
          <IconFlask2 className="h-4 w-4" />
        </CompactIconButton>
        <CompactIconButton
          label={defineSourceText("Code")}
          variant={mainView === "code" ? "secondary" : "ghost"}
          onClick={() => setMainView("code")}
          disabled={!selectedFunction || !selectedNode}
        >
          <IconCode className="h-4 w-4" />
        </CompactIconButton>
        <ApprovalsToolbarButton projectId={definition?.project_id} />
        <span className="mx-0.5 h-5 w-px bg-border" aria-hidden />
        <WorkflowTriggersToggle
          definition={definition}
          onDefinitionUpdated={setDefinition}
        />
        <WorkflowOutputFolder
          definition={definition}
          onDefinitionUpdated={setDefinition}
        />
        {definition ? (
          <WorkflowRunWithInputs
            definitionId={definition.id}
            projectId={definition.project_id}
            forms={triggerInputs}
            onStarted={(run) =>
              setRuns((current) => [run, ...current].slice(0, 50))
            }
          />
        ) : null}
        <CompactIconButton
          label={defineSourceText("Run pipeline")}
          variant="default"
          onClick={() => void runWorkflow()}
          disabled={running || !definition}
        >
          {running ? (
            <IconLoader2 className="h-4 w-4 animate-spin" />
          ) : (
            <IconPlayerPlay className="h-4 w-4" />
          )}
        </CompactIconButton>
        {latestRunIsActive ? (
          <CompactIconButton
            label={defineSourceText("Cancel latest run")}
            tooltip={
              cancellingRun
                ? defineSourceText("Cancelling run")
                : defineSourceText("Cancel latest run")
            }
            variant="outline"
            onClick={() => void cancelLatestRun()}
            disabled={cancellingRun}
          >
            {cancellingRun ? (
              <IconLoader2 className="h-4 w-4 animate-spin" />
            ) : (
              <IconSquare className="h-4 w-4" />
            )}
          </CompactIconButton>
        ) : null}
      </div>

      {activeRun && definition && !viewedRun ? (
        <WorkflowAutomationRunStatus definition={definition} run={activeRun} />
      ) : null}

      {viewedRun ? (
        <WorkflowViewedRunBanner
          run={viewedRun}
          onBackToLatest={() => setViewRunId(null)}
        />
      ) : null}

      {error || runDetailsError ? (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error ?? runDetailsError}
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-auto p-3">
        {loading && !definition ? (
          <WorkflowAutomationLoadingSkeleton />
        ) : definition && mainView === "history" ? (
          <WorkflowRunHistoryView
            definition={definition}
            runs={runs}
            branchName={activeEnvironment?.name ?? null}
            initialRunId={viewRunId}
            starting={running}
            onShowOnCanvas={(runId) => {
              // Paint that run's node statuses on the canvas; the banner
              // offers the way back to live.
              setViewRunId(runId);
              setMainView("canvas");
            }}
            onRerun={() => startWorkflowRun()}
            onRerunFrom={(nodeKey) =>
              startWorkflowRun({
                startNodeKeys: [nodeKey],
                includeDownstream: true,
              })
            }
          />
        ) : definition && mainView === "tests" ? (
          loadingRunDetails ? (
            <div className="text-sm text-muted-foreground">
              {i18nT("Loading runs...")}
            </div>
          ) : (
            <WorkflowAutomationTestsPanel
              definition={definition}
              runs={runs}
              runningScenarioId={runningScenarioId}
              saving={savingTests}
              onRun={(scenario) => void runTestScenario(scenario)}
              onSave={saveTestScenarios}
            />
          )
        ) : definition &&
          mainView === "code" &&
          selectedNode &&
          selectedFunction ? (
          <FunctionEditor
            node={selectedNode}
            functionAsset={selectedFunction}
            source={selectedFunctionSource}
            onSourceChange={(sourceCode) =>
              setFunctionSourceDrafts((current) => ({
                ...current,
                [selectedFunction.id]: sourceCode,
              }))
            }
            onSaveSource={saveFunctionSource}
            onBackToCanvas={() => setMainView("canvas")}
          />
        ) : definition ? (
          <WorkflowAutomationCanvas
            definition={definition}
            graphNodesByKey={graphNodesByKey}
            runNodesByKey={latestRunNodesByKey}
            connectorsById={connectorsById}
            nodeTypes={nodeTypes}
            onSelectNode={(node) => {
              setSelectedTrigger(null);
              setSelectedNodeKey(node.node_key);
            }}
            onSelectTrigger={(trigger) => {
              setSelectedNodeKey(null);
              setSelectedTrigger(trigger);
            }}
            onMoveNode={moveNode}
            onConnectNodes={connectNodes}
            onDisconnectNodes={disconnectNodes}
            onDeleteNode={(node) => void deleteNode(node)}
            onRunNode={(node) => void runNode(node)}
            onRunFromNode={(node) => void runFromNode(node)}
            onAddConnector={openAddConnector}
            onAddOutput={openAddOutput}
            onAddTransform={openAddTransform}
          />
        ) : (
          <div className="text-sm text-muted-foreground">
            {i18nT("Loading pipeline...")}
          </div>
        )}
      </div>

      {definition && selectedNode && mainView === "canvas" ? (
        <PipelineNodeInspectorRouter
          projectId={definition.project_id}
          definition={definition}
          transforms={transforms}
          connectors={connectors}
          graphNodesByKey={graphNodesByKey}
          nodeTypeDefinition={selectedNodeTypeDefinition}
          graphNode={graphNodesByKey.get(selectedNode.node_key) ?? null}
          node={selectedNode}
          runNode={latestRunNodesByKey.get(selectedNode.node_key) ?? null}
          onOpenChange={(open) => {
            if (!open) setSelectedNodeKey(null);
          }}
          onCreateConnector={manualBuilder.openCreateConnector}
          onTransformCreated={manualBuilder.onTransformCreated}
          onDeleteStep={(node) => void deleteNode(node)}
          deletingStep={deletingStepKey === selectedNode.node_key}
          onDefinitionUpdated={(updated) => {
            setDefinition(updated);
            void load();
          }}
          onRunNode={(node) => void runNode(node)}
          onRunFromNode={(node) => void runFromNode(node)}
          onCancelRun={() => void cancelLatestRun()}
          cancellingRun={cancellingRun}
          canCancelRun={latestRunIsActive}
          functionsById={functionById}
          onOpenFunctionEditor={(functionAsset, node) => {
            setSelectedNodeKey(node.node_key);
            setFunctionSourceDrafts((current) => ({
              ...current,
              [functionAsset.id]:
                current[functionAsset.id] ?? functionAsset.source_code,
            }));
            setMainView("code");
          }}
        />
      ) : null}
      <WorkflowTriggerConfiguration
        definition={definition}
        selectedTrigger={selectedTrigger}
        connectorsById={connectorsById}
        visible={mainView === "canvas"}
        onClose={() => setSelectedTrigger(null)}
        onDefinitionUpdated={setDefinition}
        onWebhookTestStarted={() => void load()}
      />
      <ConnectorTypeLibraryDialog
        open={addConnectorOpen}
        loading={loading}
        error={error}
        nodeTypes={connectorNodeTypes}
        onOpenChange={(open) => {
          setAddConnectorOpen(open);
          if (!open) setPendingNodePosition(null);
        }}
        onPick={(nodeType) => void addNodeType(nodeType)}
      />
      <OutputTypeLibraryDialog
        open={addOutputOpen}
        loading={loading}
        error={error}
        nodeTypes={outputNodeTypes}
        onOpenChange={(open) => {
          setAddOutputOpen(open);
          if (!open) setPendingNodePosition(null);
        }}
        onPick={(nodeType) => void addNodeType(nodeType)}
      />
      <TransformTypeLibraryDialog
        open={addTransformOpen}
        loading={loading}
        error={error}
        nodeTypes={transformNodeTypes}
        onOpenChange={(open) => {
          setAddTransformOpen(open);
          if (!open) setPendingNodePosition(null);
        }}
        onPick={(nodeType) => void addNodeType(nodeType)}
      />
      {manualBuilder.dialogs}
    </div>
  );
}
