import { useCallback, useEffect, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { apiFetchCachedArrayBufferResult } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import { attachNodeLabelsById, canMergeBinaryGraphInteractionIds, mergeBinaryGraphInteractionIds } from "./binaryGraphInteractionIds";
import { parseNetworkBinaryGraphPacked, type PackedNetworkBinaryGraph } from "./network-binary-format";
import { buildBinaryGraphParams, buildBinaryIdsGraphParams } from "./networkGraphParams";
import { mergeFilterMeta } from "./networkGraphMerge";
import { applyBinaryProjectionHeaders, preparingProjectionMeta, projectionRetryDelayMs } from "./networkProjectionStatus";
import type { GraphMeta, NetworkFilters } from "./types";

/** A building id map is retried on the projection backoff (about 3 minutes in all); a failing one only briefly. */
export const MAX_PREPARING_INTERACTION_RETRIES = 60;
export const MAX_INTERACTION_RETRIES = 4;

export interface OverviewUpgrade {
  /** The graph on screen: the first-paint overview, or a window packed without names. */
  overview: PackedNetworkBinaryGraph;
  /** Fetch and parse one packed artifact: the id map or the regular window. */
  fetchArtifact: (kind: "ids" | "window") => Promise<PackedNetworkBinaryGraph>;
  /** Whether this overview is still the graph on screen for the same load. */
  isCurrent: () => boolean;
  apply: (graph: PackedNetworkBinaryGraph, replacedOverview: boolean) => void;
  fail: () => void;
  schedule: (retry: () => void, delayMs: number) => void;
}

/**
 * Ends with a graph that has ids and names, or with a visible failure.
 *
 * A window packed without names gets them from the id map, joined by id.
 * The overview paints first without node ids or names, so until its id map is
 * merged nothing can be hovered, selected or labelled. Every way that can go
 * wrong ends interactive or visibly failed, never silently stuck:
 * - the id map is still being built (202): retry on the projection backoff;
 * - a transient error: retry a few times, then report it;
 * - the id map belongs to another projection build: load the regular window,
 *   which carries ids and names itself.
 */
export async function upgradeOverviewToInteractive(u: OverviewUpgrade, attempt = 0): Promise<void> {
  try {
    const ids = await u.fetchArtifact("ids");
    if (!u.isCurrent()) return;
    if (u.overview.interactionReady) {
      // A window: ids and selection already work; it only lacks names.
      u.apply(attachNodeLabelsById(u.overview, ids), false);
      return;
    }
    if (canMergeBinaryGraphInteractionIds(u.overview, ids)) {
      u.apply(mergeBinaryGraphInteractionIds(u.overview, ids), false);
      return;
    }
    const window = await u.fetchArtifact("window");
    if (!u.isCurrent()) return;
    if (!window.interactionReady) throw new Error("The graph window arrived without node ids");
    u.apply(window.hasNodeLabels === false ? attachNodeLabelsById(window, ids) : window, true);
  } catch (err) {
    if (!u.isCurrent()) return;
    const preparing = preparingProjectionMeta(err) !== null;
    if (attempt >= (preparing ? MAX_PREPARING_INTERACTION_RETRIES : MAX_INTERACTION_RETRIES)) {
      u.fail();
      return;
    }
    const delayMs = preparing ? projectionRetryDelayMs(attempt) : 1_000 * 2 ** attempt;
    u.schedule(() => void upgradeOverviewToInteractive(u, attempt + 1), delayMs);
  }
}

/** The graph loader's wiring: real fetches, the loader's current-graph check, and one pending retry timer. */
export function useOverviewUpgrade(deps: {
  projectId: string | null;
  colorProperty: string | null;
  binaryGraphRef: MutableRefObject<PackedNetworkBinaryGraph | null>;
  loadGenRef: MutableRefObject<number>;
  setBinaryGraph: Dispatch<SetStateAction<PackedNetworkBinaryGraph | null>>;
  setMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setFilterMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setError: Dispatch<SetStateAction<string | null>>;
}) {
  const { projectId, colorProperty, binaryGraphRef, loadGenRef, setBinaryGraph, setMeta, setFilterMeta, setError } = deps;
  const timerRef = useRef<number | null>(null);
  const clearRetry = useCallback(() => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = null;
  }, []);
  useEffect(() => clearRetry, [clearRetry]);
  return useCallback(
    (overview: PackedNetworkBinaryGraph, f: NetworkFilters, gen: number) => {
      if (!projectId) return;
      clearRetry();
      void upgradeOverviewToInteractive({
        overview,
        fetchArtifact: async (kind) => {
          const params = kind === "ids" ? buildBinaryIdsGraphParams(projectId, f) : buildBinaryGraphParams(projectId, f, colorProperty);
          const response = await apiFetchCachedArrayBufferResult(`/network/graph/binary?${params}`);
          return applyBinaryProjectionHeaders(parseNetworkBinaryGraphPacked(response.buffer), response.headers);
        },
        isCurrent: () => gen === loadGenRef.current && binaryGraphRef.current === overview,
        apply: (graph, replacedOverview) => {
          binaryGraphRef.current = graph;
          setBinaryGraph(graph);
          if (replacedOverview) {
            setMeta(graph.meta);
            setFilterMeta((prev) => mergeFilterMeta(prev, graph.meta));
          }
        },
        fail: () =>
          setError(defineSourceText("Node names and selection could not be loaded for this graph. Reload the graph to try again.")),
        schedule: (retry, delayMs) => {
          timerRef.current = window.setTimeout(() => {
            timerRef.current = null;
            retry();
          }, delayMs);
        },
      });
    },
    [projectId, colorProperty, clearRetry, binaryGraphRef, loadGenRef, setBinaryGraph, setMeta, setFilterMeta, setError],
  );
}
