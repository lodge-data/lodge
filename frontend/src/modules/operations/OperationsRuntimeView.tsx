import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { useAgentWorkspaceMutations } from "@/hooks/useAgentWorkspaceMutations";
import type { OperationRunSummary } from "@/modules/approvals/api";
import { ObjectCreationDialog } from "./ObjectCreationDialog";
import type { OperationalModel, OperationsRuntime } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { OperationsRuntimeDetail } from "./OperationsRuntimeDetail";
import { OperationsLifecycleWorkbench } from "./OperationsLifecycleWorkbench";
import { runtimeObjectSearchValue } from "./operationsRuntimeFormat";

export function OperationsRuntimeView({
  viewControl,
  workspaceId,
  projectId,
  refreshKey,
  onOpenModel,
}: {
  viewControl?: ReactNode;
  workspaceId: string;
  projectId: string | null;
  refreshKey: number;
  onOpenModel: (objectName: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [runtime, setRuntime] = useState<OperationsRuntime | null>(null);
  const [model, setModel] = useState<OperationalModel | null>(null);
  const [modelError, setModelError] = useState<string | null>(null);
  const [selectedType, setSelectedType] = useState<string | null>(null);
  const [selectedObjectId, setSelectedObjectId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [runs, setRuns] = useState<OperationRunSummary[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [modelLoading, setModelLoading] = useState(true);
  const [runsLoading, setRunsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  // Track when an unfiltered initial /runtime response already contains every
  // object (< limit) so auto-selecting the first type does not fire a duplicate
  // sequential request on mount.
  const fullUnfilteredScopeRef = useRef<string | null>(null);
  // Live refresh while the research agent mutates this workspace: objects
  // appear as the agent creates them instead of waiting for a manual reload.
  const [agentRefresh, setAgentRefresh] = useState(0);
  useAgentWorkspaceMutations(() => setAgentRefresh((n) => n + 1));

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setDebouncedQuery("");
      return;
    }
    const timer = window.setTimeout(() => setDebouncedQuery(trimmed), 200);
    return () => window.clearTimeout(timer);
  }, [query]);

  const loadRuntime = useCallback(
    async (signal?: AbortSignal) => {
      const scopeKey = `${workspaceId}:${refreshKey}:${agentRefresh}`;
      if (
        selectedType &&
        !debouncedQuery &&
        fullUnfilteredScopeRef.current === scopeKey
      ) {
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ limit: "200" });
        if (selectedType) params.set("entity_type", selectedType);
        if (debouncedQuery) params.set("query", debouncedQuery);
        const loaded = await apiFetch<OperationsRuntime>(
          `/ontology-workspaces/${workspaceId}/runtime?${params.toString()}`,
          { signal },
        );
        if (!signal?.aborted) {
          fullUnfilteredScopeRef.current =
            !selectedType && !debouncedQuery && loaded.objects.length < 200
              ? scopeKey
              : null;
          setRuntime(loaded);
        }
      } catch (err) {
        if (
          signal?.aborted ||
          (err as { name?: string } | null)?.name === "AbortError"
        )
          return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Unable to load runtime objects"),
        );
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [agentRefresh, debouncedQuery, refreshKey, selectedType, workspaceId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRuntime(controller.signal);
    return () => controller.abort();
  }, [loadRuntime, refreshKey, agentRefresh]);

  useEffect(() => {
    const controller = new AbortController();
    setModelError(null);
    setModelLoading(true);
    apiFetch<OperationalModel>(`/ontology-workspaces/${workspaceId}/model`, {
      signal: controller.signal,
    })
      .then((next) => {
        if (!controller.signal.aborted) setModel(next);
      })
      .catch((cause) => {
        if (
          controller.signal.aborted ||
          (cause as { name?: string } | null)?.name === "AbortError"
        )
          return;
        setModel(null);
        setModelError(
          cause instanceof Error
            ? cause.message
            : defineSourceText("Unable to load the lifecycle graph"),
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) setModelLoading(false);
      });
    return () => controller.abort();
  }, [agentRefresh, refreshKey, workspaceId]);

  const objectTypes = useMemo(
    () => runtime?.object_types ?? [],
    [runtime?.object_types],
  );
  const selectedObjectType =
    objectTypes.find((type) => type.name === selectedType) ?? null;
  useEffect(() => {
    setSelectedType((current) =>
      current && objectTypes.some((type) => type.name === current)
        ? current
        : (objectTypes[0]?.name ?? null),
    );
  }, [objectTypes]);

  const visibleObjects = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    return (runtime?.objects ?? []).filter((object) => {
      if (selectedType && object.entity_type !== selectedType) return false;
      if (!normalized) return true;
      return [
        object.canonical_name ?? "",
        object.entity_type_display_name,
        object.state_display_name,
        Object.values(object.properties)
          .map(runtimeObjectSearchValue)
          .join(" "),
        object.related_entities
          .map((entity) => entity.canonical_name ?? "")
          .join(" "),
      ]
        .join(" ")
        .toLowerCase()
        .includes(normalized);
    });
  }, [query, runtime?.objects, selectedType]);
  const pendingCreatedObjectIdRef = useRef<string | null>(null);

  useEffect(() => {
    setSelectedObjectId((current) => {
      const pending = pendingCreatedObjectIdRef.current;
      if (pending && visibleObjects.some((object) => object.id === pending)) {
        pendingCreatedObjectIdRef.current = null;
        return pending;
      }
      return current && visibleObjects.some((object) => object.id === current)
        ? current
        : null;
    });
  }, [visibleObjects]);

  const selectedObject = selectedObjectId
    ? (visibleObjects.find((object) => object.id === selectedObjectId) ?? null)
    : null;
  const selectedObjectIdRef = useRef<string | null>(null);

  useEffect(() => {
    selectedObjectIdRef.current = selectedObject?.id ?? null;
  }, [selectedObject?.id]);

  const loadRuns = useCallback(
    async (signal?: AbortSignal) => {
      if (!projectId || !selectedObject) {
        setRuns(null);
        return;
      }
      const targetObjectId = selectedObject.id;
      setRunsLoading(true);
      try {
        const params = new URLSearchParams({
          project_id: projectId,
          target_entity_id: targetObjectId,
          limit: "50",
        });
        const loadedRuns = await apiFetch<OperationRunSummary[]>(
          `/ontology/operation-runs?${params.toString()}`,
          { signal },
        );
        if (selectedObjectIdRef.current === targetObjectId) setRuns(loadedRuns);
      } catch (err) {
        if (
          signal?.aborted ||
          (err as { name?: string } | null)?.name === "AbortError"
        )
          return;
        if (selectedObjectIdRef.current !== targetObjectId) return;
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Unable to load operation runs"),
        );
        setRuns([]);
      } finally {
        if (!signal?.aborted && selectedObjectIdRef.current === targetObjectId)
          setRunsLoading(false);
      }
    },
    [i18nT, projectId, selectedObject],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRuns(controller.signal);
    return () => controller.abort();
  }, [loadRuns]);

  async function refreshAfterDecision() {
    await Promise.all([loadRuntime(), loadRuns()]);
  }

  if (error) {
    return (
      <div className="min-w-0 flex-1">
        {viewControl}
        <div className="m-3 rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      </div>
    );
  }

  return (
    <section className="flex min-h-0 flex-1 overflow-hidden">
      <OperationsLifecycleWorkbench
        viewControl={viewControl}
        objectTypes={objectTypes}
        objectType={selectedObjectType}
        objects={visibleObjects}
        model={model}
        modelError={modelError}
        modelLoading={modelLoading}
        query={query}
        selectedObjectId={selectedObjectId}
        loading={loading}
        onQueryChange={setQuery}
        onSelect={setSelectedObjectId}
        onSelectType={(name) => {
          setSelectedType(name);
          setSelectedObjectId(null);
        }}
        onRefresh={() => void loadRuntime()}
        onOpenModel={() => onOpenModel(selectedType ?? "")}
        truncated={runtime?.truncated ?? false}
        onCreate={
          objectTypes.length && projectId
            ? () => setCreateOpen(true)
            : undefined
        }
      />
      {selectedObject ? (
        <OperationsRuntimeDetail
          object={selectedObject}
          runs={runs ?? []}
          loadingRuns={runsLoading}
          refreshKey={refreshKey}
          onClose={() => setSelectedObjectId(null)}
          onOpenModel={onOpenModel}
          onDone={refreshAfterDecision}
        />
      ) : null}
      {projectId ? (
        <ObjectCreationDialog
          open={createOpen}
          projectId={projectId}
          types={objectTypes}
          initialType={selectedType}
          onOpenChange={setCreateOpen}
          onCreated={(object) => {
            pendingCreatedObjectIdRef.current = object.id;
            setSelectedType(object.entity_type);
            setSelectedObjectId(object.id);
            setAgentRefresh((current) => current + 1);
          }}
        />
      ) : null}
    </section>
  );
}
