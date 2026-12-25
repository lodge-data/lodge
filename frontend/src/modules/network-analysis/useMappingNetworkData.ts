/**
 * Data loader for mapping-sourced network workspaces.
 *
 * Exposes a subset of the useNetworkData API so the workspace can
 * swap loaders by ``source`` without touching canvas / stats / detail
 * components. We only implement what the mapping path actually needs
 * — search, shortest path, and entity-pipeline metrics are entity-
 * specific and intentionally unsupported here.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiFetch, ApiRequestError } from "@/api/client";
import { styleMappingNodes } from "./mapping-visuals";
import { withNodeSizes } from "./network-visual-metrics";
import type {
  GraphEdge,
  GraphNode,
  MappingConfig,
  MappingFacets,
  MappingFilterValue,
  MappingFilters,
  MappingGraphResponse,
  SizeMetric,
} from "./types";
import { DEFAULT_SIZE_METRIC } from "./types";
import { defineSourceText } from "@/lib/i18n";


interface PublicationDetail {
  id: string;
  label: string;
  source_id: string | null;
  source_name_at_publish: string;
  payload: {
    mapping: MappingConfig;
    nodes: MappingGraphResponse["nodes"];
    edges: MappingGraphResponse["edges"];
    facets: MappingFacets;
    stats: MappingGraphResponse["stats"];
  };
}

export interface UseMappingNetworkDataArgs {
  mappingId: string;
  kind: "live" | "publication";
  /** Filter state to hydrate into the first load (snapshot replay). */
  initialFilters?: MappingFilters;
  /** Size nodes without a numeric ``size_by_col``: ``degree`` scales by
   *  connections, anything else is uniform. Defaults to uniform. */
  sizeMetric?: SizeMetric;
}

export interface UseMappingNetworkDataResult {
  nodes: GraphNode[];
  edges: GraphEdge[];
  mapping: MappingConfig | null;
  facets: MappingFacets;
  filters: MappingFilters;
  loading: boolean;
  error: string | null;
  /** Merge-overwrite patch of the current filter state; re-fetches. */
  applyFilters: (patch: MappingFilters) => void;
  /** Reset to an empty filter state and re-fetch. */
  resetFilters: () => void;
  /** True when the mapping's numeric ``size_by_col`` sizes the nodes, which
   *  makes the connections toggle moot. */
  sizedByColumn: boolean;
}

/**
 * Does a single node value pass a single catalog filter?
 *
 * Exported so the filter predicate is testable without spinning up
 * the rest of the hook. ``kind`` is the catalog-declared type and
 * must match the shape of ``filter`` — ``multi`` expects an array,
 * ``range``/``daterange`` expect ``{min, max}``.
 */
export function matchesFilter(
  value: unknown,
  filter: MappingFilterValue,
  kind: "multi" | "range" | "daterange",
): boolean {
  if (kind === "multi" && Array.isArray(filter)) {
    if (filter.length === 0) return true;
    return filter.some((v) => String(v) === String(value ?? ""));
  }
  if ((kind === "range" || kind === "daterange") && !Array.isArray(filter)) {
    const { min, max } = filter;
    if (value === null || value === undefined) return false;
    if (min !== null && min !== undefined) {
      if (kind === "range") {
        if (typeof value !== "number") return false;
        if (value < (min as number)) return false;
      } else {
        if (String(value) < String(min)) return false;
      }
    }
    if (max !== null && max !== undefined) {
      if (kind === "range") {
        if (typeof value !== "number") return false;
        if (value > (max as number)) return false;
      } else {
        if (String(value) > String(max)) return false;
      }
    }
    return true;
  }
  return true;
}

/**
 * Client-side filter for publication payloads (no backend round-trip).
 *
 * Exported for unit tests. Filters with empty/unset values are a
 * no-op; filters referencing columns that aren't in the mapping
 * catalog are skipped (never throw — the UI trusts the catalog).
 */
export function filterPayload(
  payload: {
    mapping?: MappingConfig | null;
    nodes: MappingGraphResponse["nodes"];
    edges: MappingGraphResponse["edges"];
  },
  filters: MappingFilters,
): {
  nodes: MappingGraphResponse["nodes"];
  edges: MappingGraphResponse["edges"];
} {
  const { mapping, nodes: allNodes, edges: allEdges } = payload;
  // ``mapping`` and ``mapping.filters`` are optional because some
  // payload shapes (e.g. entity-graph publications) ship without a
  // mapping block. Without them there's no catalog to validate
  // ``filters`` against, so the only safe behaviour is to pass the
  // raw nodes/edges through. The pane router routes those payloads
  // to a different viewer; this guard is defence in depth so a
  // miswired source can't crash the whole pane.
  const catalog = new Map((mapping?.filters ?? []).map((f) => [f.col, f]));

  const entries = Object.entries(filters).filter(([, v]) => {
    if (Array.isArray(v)) return v.length > 0;
    return v.min !== null || v.max !== null;
  });
  if (entries.length === 0) {
    return { nodes: allNodes, edges: allEdges };
  }

  const keptNodes = allNodes.filter((n) =>
    entries.every(([col, value]) => {
      const spec = catalog.get(col);
      if (!spec) return true;
      return matchesFilter(n[col], value, spec.type);
    }),
  );
  const keptIds = new Set(keptNodes.map((n) => String(n.id)));
  const keptEdges = allEdges.filter(
    (e) => keptIds.has(String(e.source)) && keptIds.has(String(e.target)),
  );
  return { nodes: keptNodes, edges: keptEdges };
}

export function useMappingNetworkData({
  mappingId,
  kind,
  initialFilters,
  sizeMetric = DEFAULT_SIZE_METRIC,
}: UseMappingNetworkDataArgs): UseMappingNetworkDataResult {
  const [mapping, setMapping] = useState<MappingConfig | null>(null);
  const [facets, setFacets] = useState<MappingFacets>({});
  const [filters, setFilters] = useState<MappingFilters>(
    () => initialFilters ?? {},
  );
  const [rawNodes, setRawNodes] = useState<MappingGraphResponse["nodes"]>([]);
  const [rawEdges, setRawEdges] = useState<MappingGraphResponse["edges"]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Cache the full publication payload (pub mode only) so filter
  // changes don't refetch — the API returns nodes+edges+facets in one
  // payload, capped at 50MB by the publish service.
  const publicationRef = useRef<PublicationDetail | null>(null);
  const reqIdRef = useRef(0);

  const loadLive = useCallback(
    async (activeFilters: MappingFilters) => {
      const reqId = ++reqIdRef.current;
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams();
        const hasFilters = Object.keys(activeFilters).length > 0;
        if (hasFilters) {
          // Convert multi-select arrays to {values} payloads ourselves
          // — the backend accepts ``{col: [v1,v2]}`` for multi and
          // ``{col: {min,max}}`` for range/daterange. Matches the
          // build_filter_clauses contract.
          const payload: Record<string, unknown> = {};
          for (const [col, value] of Object.entries(activeFilters)) {
            if (Array.isArray(value)) {
              if (value.length > 0) payload[col] = value;
            } else if (value.min !== null || value.max !== null) {
              payload[col] = value;
            }
          }
          if (Object.keys(payload).length > 0) {
            params.set("filters", JSON.stringify(payload));
          }
        }
        const suffix = params.toString() ? `?${params}` : "";
        const [mappingRow, facetPayload, graph] = await Promise.all([
          apiFetch<MappingConfig>(`/network/mappings/${mappingId}`),
          apiFetch<MappingFacets>(`/network/mappings/${mappingId}/facets`),
          apiFetch<MappingGraphResponse>(
            `/network/mappings/${mappingId}/graph${suffix}`,
          ),
        ]);
        if (reqId !== reqIdRef.current) return;
        setMapping(mappingRow);
        setFacets(facetPayload);
        setRawNodes(graph.nodes);
        setRawEdges(graph.edges);
      } catch (err) {
        if (reqId !== reqIdRef.current) return;
        const msg =
          err instanceof ApiRequestError
            ? (err.detail ?? err.message)
            : err instanceof Error
              ? err.message
              : "Failed to load mapping graph";
        setError(msg);
      } finally {
        if (reqId === reqIdRef.current) setLoading(false);
      }
    },
    [mappingId],
  );

  const loadPublication = useCallback(
    async (activeFilters: MappingFilters) => {
      const reqId = ++reqIdRef.current;
      setLoading(true);
      setError(null);
      try {
        // Publications ship their full payload (mapping + nodes +
        // edges + facets) in one response. We fetch once and filter
        // client-side — keeps this change frontend-only.
        let detail = publicationRef.current;
        if (!detail || detail.id !== mappingId) {
          detail = await apiFetch<PublicationDetail>(
            `/publications/${mappingId}`,
          );
          publicationRef.current = detail;
        }
        if (reqId !== reqIdRef.current) return;
        if (!detail.payload?.mapping) {
          // Entity-graph publications (and any other non-mapping
          // publication shape) have no ``mapping`` block. The pane
          // router should have dispatched these to the entity viewer;
          // surface a clear error if we somehow ended up here so the
          // UI shows a recoverable message instead of crashing on
          // ``mapping.filters``.
          throw new Error(
            defineSourceText("This publication is not a mapping snapshot. Pick it from the dropdown to load the correct viewer."),
          );
        }
        setMapping(detail.payload.mapping);
        setFacets(detail.payload.facets);
        const filtered = filterPayload(detail.payload, activeFilters);
        setRawNodes(filtered.nodes);
        setRawEdges(filtered.edges);
      } catch (err) {
        if (reqId !== reqIdRef.current) return;
        const msg =
          err instanceof ApiRequestError
            ? (err.detail ?? err.message)
            : err instanceof Error
              ? err.message
              : "Failed to load publication";
        setError(msg);
      } finally {
        if (reqId === reqIdRef.current) setLoading(false);
      }
    },
    [mappingId],
  );

  const load = useCallback(
    (next: MappingFilters) => {
      if (kind === "publication") void loadPublication(next);
      else void loadLive(next);
    },
    [kind, loadLive, loadPublication],
  );

  // Initial + on-id/kind change. Filter state is reset to the
  // hydration input so snapshot replay doesn't re-fetch twice.
  const initialFiltersRef = useRef(initialFilters);
  useEffect(() => {
    publicationRef.current = null;
    const hydrate = initialFiltersRef.current ?? {};
    setFilters(hydrate);
    load(hydrate);
  }, [mappingId, kind, load]);

  const applyFilters = useCallback(
    (patch: MappingFilters) => {
      setFilters((prev) => {
        const next = { ...prev, ...patch };
        // Drop keys that are empty arrays or fully-null ranges so the
        // URL/snapshot stays minimal.
        for (const [k, v] of Object.entries(next)) {
          if (Array.isArray(v) && v.length === 0) delete next[k];
          else if (
            !Array.isArray(v) &&
            (v.min === null || v.min === undefined) &&
            (v.max === null || v.max === undefined)
          )
            delete next[k];
        }
        load(next);
        return next;
      });
    },
    [load],
  );

  const resetFilters = useCallback(() => {
    setFilters({});
    load({});
  }, [load]);

  const styled = useMemo(() => {
    if (!mapping) {
      return {
        nodes: [] as GraphNode[],
        edges: [] as GraphEdge[],
        sizedByColumn: false,
      };
    }
    return styleMappingNodes(rawNodes, rawEdges, {
      color_by_col: mapping.color_by_col,
      size_by_col: mapping.size_by_col,
    });
  }, [mapping, rawNodes, rawEdges]);
  const { edges, sizedByColumn } = styled;
  // A numeric size column already sized the nodes; otherwise only ``val``
  // changes with the size mode, so the toggle never re-styles the graph.
  const nodes = useMemo(
    () =>
      styled.sizedByColumn
        ? styled.nodes
        : withNodeSizes(styled.nodes, sizeMetric),
    [styled, sizeMetric],
  );

  return {
    nodes,
    edges,
    sizedByColumn,
    mapping,
    facets,
    filters,
    loading,
    error,
    applyFilters,
    resetFilters,
  };
}
