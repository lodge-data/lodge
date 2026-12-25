import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { defineSourceText } from "@/lib/i18n";
import {
  DEFAULT_MODEL_STUDIO_TAB,
  MODEL_STUDIO_TAB_RESOURCES,
  visibleModelStudioTabs,
  type ModelStudioResource,
  type ModelStudioTab,
} from "./modelStudioTabs";

import {
  fetchModelCard,
  fetchModelCardHistory,
  fetchModelComputeCapacity,
  fetchModelDeployments,
  fetchModels,
  fetchModelServingCapacity,
  type ModelAsset,
  type ModelCard,
  type ModelComputeCapacity,
  type ModelDeployment,
  type ModelRelease,
  type ModelRun,
  type ModelServingCapacity,
  type ModelVersion,
} from "./api";
import { fetchAllRunHistory, fetchAvailableHistory } from "./historyApi";
import {
  fetchModelRuntimeCatalog,
  type ModelRuntimeCatalog,
} from "./runtimeApi";

export const ACTIVE_STATUSES = new Set([
  "queued",
  "provisioning",
  "running",
  "cancelling",
  "stopping",
]);

function message(reason: unknown): string {
  return reason instanceof Error
    ? reason.message
    : defineSourceText("Request failed");
}

export interface ModelStudioState {
  models: ModelAsset[] | null;
  selectedModel: ModelAsset | null;
  capacity: ModelComputeCapacity | null;
  servingCapacity: ModelServingCapacity | null;
  runs: ModelRun[];
  versions: ModelVersion[];
  releases: ModelRelease[];
  runtimeCatalog: ModelRuntimeCatalog | null;
  deployments: ModelDeployment[];
  card: ModelCard | null;
  cardHistory: ModelCard[];
  loadingResources: Record<ModelStudioResource, boolean>;
  missingHistory: boolean;
  /** Saved runs, versions or releases this person may not open. */
  restrictedHistory: number;
  /** Saved runs, versions or releases the server is still verifying. */
  pendingVerification: number;
  loadingMoreHistory: boolean;
  errors: Record<string, string>;
  refreshAll: () => Promise<void>;
  refreshSelected: () => Promise<void>;
  replaceModel: (model: ModelAsset) => void;
  replaceRun: (run: ModelRun) => void;
  replaceVersion: (version: ModelVersion) => void;
  replaceDeployment: (deployment: ModelDeployment) => void;
  replaceCard: (card: ModelCard) => void;
}

export function useModelStudio(
  projectId: string,
  selectedModelId: string | null,
  requestedTab: ModelStudioTab = DEFAULT_MODEL_STUDIO_TAB,
  codeOutputRequested = false,
): ModelStudioState {
  const [models, setModels] = useState<ModelAsset[] | null>(null);
  const [capacity, setCapacity] = useState<ModelComputeCapacity | null>(null);
  const [servingCapacity, setServingCapacity] =
    useState<ModelServingCapacity | null>(null);
  const [runs, setRuns] = useState<ModelRun[]>([]);
  const [versions, setVersions] = useState<ModelVersion[]>([]);
  const [releases, setReleases] = useState<ModelRelease[]>([]);
  const [runtimeCatalog, setRuntimeCatalog] =
    useState<ModelRuntimeCatalog | null>(null);
  const [deployments, setDeployments] = useState<ModelDeployment[]>([]);
  const [card, setCard] = useState<ModelCard | null>(null);
  const [cardHistory, setCardHistory] = useState<ModelCard[]>([]);
  const [missingHistory, setMissingHistory] = useState<Record<string, boolean>>({});
  const [restrictedHistory, setRestrictedHistory] = useState<Record<string, number>>({});
  const [pendingHistory, setPendingHistory] = useState<Record<string, number>>({});
  const [loadingHistory, setLoadingHistory] = useState<Record<string, boolean>>({});
  const [settledPortfolio, setSettledPortfolio] = useState<{ key: string; resources: string[] }>({ key: "", resources: [] });
  const [settled, setSettled] = useState<{ key: string; resources: string[] }>({
    key: "", resources: [],
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const portfolioRequest = useRef<{ key: string; pending: Map<string, Promise<void>> } | null>(null);
  const selectionRequest = useRef<{ key: string; pending: Map<string, Promise<void>>; loaded: Set<string>; lastTab: ModelStudioTab | null } | null>(null);
  const selectionKey = `${projectId}/${selectedModelId ?? ""}`;
  const latestSelection = useRef(selectionKey);
  useLayoutEffect(() => { latestSelection.current = selectionKey; }, [selectionKey]);
  const runMutations = useRef({ sequence: 0, updated: new Map<string, number>() });

  const selectedModel = useMemo(
    () => models?.find((model) => model.id === selectedModelId) ?? null,
    [models, selectedModelId],
  );

  const tab = models === null || visibleModelStudioTabs(selectedModel).some((item) => item.id === requestedTab)
    ? requestedTab : DEFAULT_MODEL_STUDIO_TAB;

  const refreshPortfolio = useCallback(async () => {
    if (portfolioRequest.current?.key !== projectId) {
      portfolioRequest.current = { key: projectId, pending: new Map() };
      setSettledPortfolio({ key: projectId, resources: [] });
      setModels(null);
      setCapacity(null);
      setServingCapacity(null);
    }
    const context = portfolioRequest.current;
    function load<T>(key: string, fetch: () => Promise<T>, apply: (value: T) => void, clear: () => void) {
      const pending = context.pending.get(key);
      if (pending) return pending;
      const request = fetch().then((value) => {
        if (portfolioRequest.current !== context) return;
        apply(value);
        setErrors((current) => ({ ...current, [key]: "" }));
      }, (reason: unknown) => {
        if (portfolioRequest.current !== context) return;
        clear();
        setErrors((current) => ({ ...current, [key]: message(reason) }));
      }).finally(() => {
        context.pending.delete(key);
        if (portfolioRequest.current === context) {
          setSettledPortfolio((current) => ({ key: projectId, resources: current.resources.includes(key) ? current.resources : [...current.resources, key] }));
        }
      });
      context.pending.set(key, request);
      return request;
    }
    await Promise.all([
      load("models", () => fetchModels(projectId), setModels, () => setModels(null)),
      load("compute", () => fetchModelComputeCapacity(projectId), setCapacity, () => setCapacity(null)),
      load("serving", () => fetchModelServingCapacity(projectId), setServingCapacity, () => setServingCapacity(null)),
    ]);
  }, [projectId]);

  const refreshSelected = useCallback(async (force = true) => {
    if (selectionRequest.current?.key !== selectionKey) {
      selectionRequest.current = { key: selectionKey, pending: new Map(), loaded: new Set(), lastTab: null };
      runMutations.current = { sequence: 0, updated: new Map() };
      setSettled({ key: selectionKey, resources: [] });
      setMissingHistory({});
      setRestrictedHistory({});
      setPendingHistory({});
      setLoadingHistory({});
      setRuns([]);
      setVersions([]);
      setReleases([]);
      setDeployments([]);
      setRuntimeCatalog(null);
      setCard(null);
      setCardHistory([]);
      setErrors((current) => Object.fromEntries(
        Object.entries(current).filter(([key]) => ["models", "compute", "serving"].includes(key)),
      ));
    }
    if (!selectedModelId) return;
    const context = selectionRequest.current;
    const changedTab = context.lastTab !== tab;
    context.lastTab = tab;
    const resources = new Set(MODEL_STUDIO_TAB_RESOURCES[tab]);
    if (tab === "code" && codeOutputRequested) resources.add("runs");
    if (tab === "cards") {
      resources.add("versions");
      resources.add("cardHistory");
    }
    function load<T>(key: ModelStudioResource, fetch: () => Promise<T>, apply: (value: T) => void, clear: () => void) {
      if (!resources.has(key)) return Promise.resolve();
      const pending = context.pending.get(key);
      if (pending) return pending;
      if (!force && !changedTab && context.loaded.has(key)) return Promise.resolve();
      const request = fetch().then((value) => {
        if (selectionRequest.current !== context) return;
        context.loaded.add(key);
        apply(value);
        setErrors((current) => ({ ...current, [key]: "" }));
      }, (reason: unknown) => {
        if (selectionRequest.current !== context) return;
        context.loaded.delete(key);
        clear();
        setErrors((current) => ({ ...current, [key]: message(reason) }));
      }).finally(() => {
        context.pending.delete(key);
        if (selectionRequest.current === context) {
          setSettled((current) => ({ key: selectionKey, resources: current.resources.includes(key) ? current.resources : [...current.resources, key] }));
        }
      });
      context.pending.set(key, request);
      return request;
    }
    function history<T extends { id: string }>(key: "runs" | "versions" | "releases", apply: (rows: T[]) => void) {
      return load(key, async () => {
        const previewing = key !== "releases" && !context.loaded.has(key);
        if (previewing) {
          setLoadingHistory((current) => ({ ...current, [key]: true }));
        }
        try {
          if (previewing) {
            const preview = await fetchAvailableHistory<T>(selectedModelId!, key, { limit: 5 });
            if (selectionRequest.current !== context) return preview;
            apply(preview.items);
            setMissingHistory((current) => ({ ...current, [key]: preview.missingEvidence > 0 }));
            setRestrictedHistory((current) => ({ ...current, [key]: preview.restricted }));
            setPendingHistory((current) => ({ ...current, [key]: preview.pendingVerification }));
            setSettled((current) => ({ key: selectionKey, resources: current.resources.includes(key) ? current.resources : [...current.resources, key] }));
          }
          return await (key === "runs"
            ? fetchAllRunHistory<T>(selectedModelId!)
            : fetchAvailableHistory<T>(selectedModelId!, key));
        } finally {
          if (previewing && selectionRequest.current === context) {
            setLoadingHistory((current) => ({ ...current, [key]: false }));
          }
        }
      }, (result) => {
        apply(result.items);
        setMissingHistory((current) => ({ ...current, [key]: result.missingEvidence > 0 }));
        setRestrictedHistory((current) => ({ ...current, [key]: result.restricted }));
        setPendingHistory((current) => ({ ...current, [key]: result.pendingVerification }));
      }, () => {
        apply([]);
        setMissingHistory((current) => ({ ...current, [key]: false }));
        setRestrictedHistory((current) => ({ ...current, [key]: 0 }));
        setPendingHistory((current) => ({ ...current, [key]: 0 }));
      });
    }
    const runSequence = runMutations.current.sequence;
    await Promise.all([
      load("card", () => fetchModelCard(selectedModelId), setCard, () => setCard(null)),
      history("runs", (items: ModelRun[]) => setRuns((current) => {
        const changed = current.filter((run) => (runMutations.current.updated.get(run.id) ?? 0) > runSequence);
        const changedIds = new Set(changed.map((run) => run.id));
        return [...changed, ...items.filter((run) => !changedIds.has(run.id))];
      })),
      history("versions", setVersions),
      history("releases", setReleases),
      load("deployments", () => fetchModelDeployments(selectedModelId), setDeployments, () => setDeployments([])),
      load("cardHistory", () => fetchModelCardHistory(selectedModelId), setCardHistory, () => setCardHistory([])),
      load("runtimes", () => fetchModelRuntimeCatalog(selectedModelId), setRuntimeCatalog, () => setRuntimeCatalog(null)),
    ]);
  }, [selectedModelId, selectionKey, tab, codeOutputRequested]);

  const refreshAll = useCallback(async () => {
    await Promise.all([refreshPortfolio(), refreshSelected()]);
  }, [refreshPortfolio, refreshSelected]);

  useEffect(() => {
    void refreshPortfolio();
    return () => { portfolioRequest.current = null; };
  }, [refreshPortfolio]);
  useEffect(() => {
    void refreshSelected(false);
  }, [refreshSelected]);
  useEffect(() => () => { selectionRequest.current = null; }, [selectionKey]);

  const active = (MODEL_STUDIO_TAB_RESOURCES[tab].includes("runs") || (tab === "code" && codeOutputRequested)) &&
    runs.some((run) => ACTIVE_STATUSES.has(run.status));
  const activeDeployment = MODEL_STUDIO_TAB_RESOURCES[tab].includes("deployments") &&
    deployments.some((row) => ACTIVE_STATUSES.has(row.status));
  useEffect(() => {
    if (!active && !activeDeployment) return;
    const handle = window.setInterval(() => void refreshAll(), 5_000);
    return () => window.clearInterval(handle);
  }, [active, activeDeployment, refreshAll]);
  // Each history request verifies more entries and stores their evidence, so
  // asking again while some are pending converges on the complete history.
  const pendingVerification = Object.values(pendingHistory).reduce((sum, value) => sum + value, 0);
  useEffect(() => {
    if (pendingVerification === 0) return;
    const handle = window.setTimeout(() => void refreshSelected(true), 3_000);
    return () => window.clearTimeout(handle);
  }, [pendingVerification, pendingHistory, refreshSelected]);

  return {
    models,
    selectedModel,
    capacity,
    servingCapacity,
    runs,
    versions,
    releases,
    runtimeCatalog,
    deployments,
    card,
    cardHistory,
    loadingResources: {
      compute: settledPortfolio.key !== projectId || !settledPortfolio.resources.includes("compute"),
      serving: settledPortfolio.key !== projectId || !settledPortfolio.resources.includes("serving"),
      ...Object.fromEntries(
      ["runs", "versions", "releases", "deployments", "card", "cardHistory", "runtimes"].map(
        (key) => [key, Boolean(selectedModelId) && (settled.key !== selectionKey || !settled.resources.includes(key))],
      ),
      ),
    } as Record<ModelStudioResource, boolean>,
    missingHistory: Object.values(missingHistory).some(Boolean),
    restrictedHistory: Object.values(restrictedHistory).reduce((sum, value) => sum + value, 0),
    pendingVerification,
    loadingMoreHistory: Object.values(loadingHistory).some(Boolean),
    errors,
    refreshAll,
    refreshSelected,
    replaceModel: (model) =>
      setModels((current) => {
        if (!current) return [model];
        return current.some((row) => row.id === model.id)
          ? current.map((row) => (row.id === model.id ? model : row))
          : [model, ...current];
      }),
    replaceRun: (run) => {
      if (latestSelection.current !== selectionKey || run.model_id !== selectedModelId) return;
      runMutations.current.sequence += 1;
      runMutations.current.updated.set(run.id, runMutations.current.sequence);
      setRuns((current) => [run, ...current.filter((row) => row.id !== run.id)]);
    },
    replaceVersion: (version) => {
      if (latestSelection.current !== selectionKey || version.model_id !== selectedModelId) return;
      setVersions((current) =>
        [version, ...current.filter((row) => row.id !== version.id)].sort(
          (left, right) => right.version - left.version,
        ),
      );
    },
    replaceDeployment: (deployment) => {
      if (latestSelection.current !== selectionKey || deployment.model_id !== selectedModelId) return;
      setDeployments((current) => [deployment, ...current.filter((row) => row.id !== deployment.id)]);
    },
    replaceCard: (nextCard) => {
      if (latestSelection.current !== selectionKey || nextCard.model_id !== selectedModelId) return;
      setCard(nextCard);
      setCardHistory((current) => [
        nextCard,
        ...current.filter((row) => row.id !== nextCard.id),
      ]);
    },
  };
}
