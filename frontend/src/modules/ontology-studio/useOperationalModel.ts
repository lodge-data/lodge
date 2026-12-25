import { defineSourceText } from "@/lib/i18n";
import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { useAgentWorkspaceMutations } from "@/hooks/useAgentWorkspaceMutations";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import {
  buildOperationsWorkbench,
  type OperationsWorkbenchModel,
} from "@/modules/operations/operationsWorkbenchModel";
import {
  listOperationalRules,
  type OperationalRule,
} from "@/modules/operations/operationalRulesApi";
import type { OperationalModel } from "@/modules/operations/types";

const EMPTY_TYPES: EntityType[] = [];

const EMPTY_WORKBENCH: OperationsWorkbenchModel = {
  objects: [],
  actions: [],
  issues: [],
  targets: new Map(),
};

interface Loaded {
  model: OperationalModel;
  entityTypes: EntityType[];
}

/**
 * In-flight and completed reads, keyed by workspace + project + refresh token.
 *
 * The Studio renders one section at a time, so Actions -> Rules -> Map ->
 * Validation unmounts and remounts this hook four times. Without this, each
 * visit re-pays the derived model, which the server recomputes from three
 * definition tables on every call. The workspace this replaced fetched once
 * at container level and shared it across its tabs; this keeps that property
 * without hoisting the state back into the shell.
 *
 * Bounded to a handful of entries and keyed on the refresh token, so a
 * refresh or an agent mutation misses the cache by construction rather than
 * needing explicit invalidation.
 */
const MODEL_CACHE = new Map<string, Promise<Loaded>>();
const RULES_CACHE = new Map<string, Promise<OperationalRule[]>>();
const MAX_ENTRIES = 4;

function remember<T>(cache: Map<string, Promise<T>>, key: string, load: () => Promise<T>) {
  const hit = cache.get(key);
  if (hit) return hit;
  // A rejected read is evicted so the next mount retries instead of
  // replaying the failure forever.
  const pending = load().catch((err: unknown) => {
    cache.delete(key);
    throw err;
  });
  cache.set(key, pending);
  for (const stale of [...cache.keys()].slice(0, Math.max(0, cache.size - MAX_ENTRIES))) {
    cache.delete(stale);
  }
  return pending;
}

export interface OperationalModelState {
  model: OperationalModel | null;
  workbench: OperationsWorkbenchModel;
  /** Every active type in the project: operational objects and world records. */
  entityTypes: EntityType[];
  rules: OperationalRule[];
  /** The rules read is separate from the model read and lands on its own. */
  rulesLoading: boolean;
  rulesError: string | null;
  loading: boolean;
  error: string | null;
}

/**
 * The derived operational graph for a project: object types, the action types
 * that target them, and the edges between.
 *
 * Recomputed server-side from three definition tables on every call rather
 * than stored, which is what makes it the honest check that a definition edit
 * landed where its author meant it to.
 */
export function useOperationalModel(
  workspaceId: string | null,
  projectId: string | null,
  refreshToken: number,
): OperationalModelState {
  // One state value stamped with the request it answers, so "still loading"
  // is a mismatch rather than a flag set synchronously inside the effect.
  // Switching workspace is then loading again with no extra render, and a
  // slow response for a previous request cannot land on this one.
  const [nonce, setNonce] = useState(0);
  const key = `${workspaceId ?? ""}|${projectId ?? ""}|${refreshToken}|${nonce}`;
  const [result, setResult] = useState<{
    key: string;
    loaded: Loaded | null;
    error: string | null;
  } | null>(null);
  const [rulesState, setRulesState] = useState<{
    key: string;
    rules: OperationalRule[] | null;
    error: string | null;
  } | null>(null);

  useEffect(() => {
    if (!workspaceId || !projectId) return;
    let live = true;
    remember(MODEL_CACHE, key, async () => {
      const [model, entityTypes] = await Promise.all([
        apiFetch<OperationalModel>(`/ontology-workspaces/${workspaceId}/model`),
        apiFetch<EntityType[]>(
          `/admin/entity-types?project_id=${projectId}&include_deprecated=false`,
        ),
      ]);
      return { model, entityTypes: entityTypes ?? [] };
    })
      .then((loaded) => {
        if (live) setResult({ key, loaded, error: null });
      })
      .catch((err: unknown) => {
        if (!live) return;
        // A model that failed to load must not read as "this project has no
        // objects" -- that is a materially different claim.
        setResult({
          key,
          loaded: null,
          error:
            err instanceof Error
              ? err.message
              : defineSourceText("Unable to load the operational model"),
        });
      });
    return () => {
      live = false;
    };
  }, [key, projectId, workspaceId]);

  // Rules trail in rather than gating the model: they are a separate read
  // against a separate table, and the model is what most sections render.
  useEffect(() => {
    if (!projectId) return;
    let live = true;
    remember(RULES_CACHE, key, () => listOperationalRules(projectId))
      .then((rules) => {
        if (live) setRulesState({ key, rules, error: null });
      })
      .catch((err: unknown) => {
        if (!live) return;
        setRulesState({
          key,
          rules: [],
          error: err instanceof Error ? err.message : defineSourceText("Could not load rules"),
        });
      });
    return () => {
      live = false;
    };
  }, [key, projectId]);

  // Live refresh while the research agent builds the model out from under us.
  useAgentWorkspaceMutations(() => setNonce((current) => current + 1));

  const fresh = result?.key === key ? result : null;
  const loaded = fresh?.loaded ?? null;
  const model = loaded?.model ?? null;
  const freshRules = rulesState?.key === key ? rulesState : null;

  // Memoized on the loaded pair, whose identity is stable because it comes
  // from the cache entry rather than being rebuilt each render.
  const workbench = useMemo(
    () =>
      loaded ? buildOperationsWorkbench(loaded.model, loaded.entityTypes) : EMPTY_WORKBENCH,
    [loaded],
  );

  return {
    model,
    workbench,
    entityTypes: loaded?.entityTypes ?? EMPTY_TYPES,
    rules: freshRules?.rules ?? [],
    rulesLoading: freshRules === null,
    rulesError: freshRules?.error ?? null,
    loading: fresh === null,
    error: fresh?.error ?? null,
  };
}
