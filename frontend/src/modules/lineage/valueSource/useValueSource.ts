import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLatest } from "@/hooks/useLatest";
import { ApiRequestError, extractErrorMessage } from "@/api/response";
import type { PropertyProvenanceResponse } from "@/modules/network-analysis/types";
import { refKey } from "../../../../../sdks/typescript/src/value_refs";
import { fetchFullUpstream, type AssetTraceResponse, type LineageResponse } from "../api";
import {
  fetchEntityRecord,
  fetchSourceRow,
  fetchTableLineage,
  fetchValueChain,
  fetchValueProvenance,
  fetchValueRecords,
  fetchValueUpstream,
  type ValueRecord,
} from "./valueSourceApi";
import type { ValueRef } from "./valueMenuRequest";
import { lineageNodeKey } from "../lineageFolding";
import { valueLineageGraph } from "./valueLineageGraph";
import type { ValueSource } from "./valueSourceModel";

export type Load<T> =
  | { status: "loading" }
  | { status: "ready"; data: T }
  | { status: "error"; message: string; signedOut: boolean; missing: boolean };

const LOADING = { status: "loading" } as const;
const NO_PAGES: PropertyProvenanceResponse[] = [];

export function failed(error: unknown): Extract<Load<never>, { status: "error" }> {
  return {
    status: "error",
    message: extractErrorMessage(error, String(error)),
    signedOut: error instanceof ApiRequestError && error.status === 401,
    // The thing read is gone (a row no longer in the table, a deleted
    // record), as opposed to a read that failed.
    missing: error instanceof ApiRequestError && (error.status === 404 || error.status === 410),
  };
}

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** Runs `load` whenever `key` changes, aborting the previous read. A null
 *  key loads nothing. (usePolledFetch does not keep the error's status,
 *  which the menu needs to ask a signed-out viewer to sign in.) */
function useLoad<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
): Load<T> | null {
  const [state, setState] = useState<Load<T> | null>(null);
  const loadRef = useLatest(load);
  useEffect(() => {
    if (key === null) {
      setState(null);
      return;
    }
    const abort = new AbortController();
    setState(LOADING);
    loadRef.current(abort.signal).then(
      (data) => !abort.signal.aborted && setState({ status: "ready", data }),
      (error) => !isAbort(error) && !abort.signal.aborted && setState(failed(error)),
    );
    return () => abort.abort();
  }, [key, loadRef]);
  return state;
}

export interface ProvenancePages {
  records: PropertyProvenanceResponse["records"];
  summary: PropertyProvenanceResponse["summary"];
  hasMore: boolean;
  nextCursor: string | null;
}

/** The project a value belongs to: the host's own, or, for a published
 *  app's host, the one the value's upstream read names. */
function projectOf(hint: string | null, upstream: Load<AssetTraceResponse> | null) {
  return hint ?? (upstream?.status === "ready" ? upstream.data.origin.project_id : null);
}

/** The stored value a reference's source rows are read for: its property,
 *  or, for a record tagged without one, the record's name, which is how a
 *  record is shown. A relationship has no name, so it has none. */
function tracedProperty(ref: ValueRef): string | null {
  return ref.property ?? (ref.entityId ? "canonical_name" : null);
}

/** Loads what the menu needs for one value as soon as it opens: what feeds
 *  it, its whole upstream chain and the provenance records of the value
 *  `tracedProperty` names.
 *  The chain is read on open so "Show lineage" has it by the time it is
 *  chosen. */
export function useValueSource(ref: ValueRef, projectIdHint: string | null) {
  const key = refKey(ref);
  const upstream =
    useLoad<AssetTraceResponse>(key, (signal) => fetchValueUpstream(ref, signal)) ?? LOADING;
  const chain =
    useLoad<LineageResponse>(key, (signal) => fetchValueChain(ref, signal)) ?? LOADING;
  const property = tracedProperty(ref);
  const firstPage = useLoad(property ? key : null, (signal) =>
    fetchValueProvenance({ ...ref, property: property as string }, null, signal),
  );
  // Later pages, and a failure reading one, belong to the value they were
  // read for; a new value starts over.
  const [more, setMore] = useState<{
    key: string;
    pages: PropertyProvenanceResponse[];
    loading: boolean;
    error: Extract<Load<never>, { status: "error" }> | null;
  }>({ key, pages: NO_PAGES, loading: false, error: null });
  const current = useMemo(
    () => (more.key === key ? more : { key, pages: NO_PAGES, loading: false, error: null }),
    [more, key],
  );
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), [key]);

  const provenance = useMemo<Load<ProvenancePages> | null>(() => {
    if (current.error) return current.error;
    if (firstPage?.status !== "ready") return firstPage;
    const pages = [firstPage.data, ...current.pages];
    const last = pages[pages.length - 1] as PropertyProvenanceResponse;
    return {
      status: "ready",
      data: {
        records: pages.flatMap((page) => page.records),
        summary: firstPage.data.summary,
        hasMore: last.pagination?.has_more ?? false,
        nextCursor: last.pagination?.next_cursor ?? null,
      },
    };
  }, [firstPage, current.pages, current.error]);

  const loadMore = useCallback(async () => {
    if (
      !property ||
      provenance?.status !== "ready" ||
      !provenance.data.nextCursor ||
      current.loading
    ) {
      return;
    }
    abort.current = new AbortController();
    setMore({ ...current, loading: true });
    try {
      const page = await fetchValueProvenance(
        { ...ref, property },
        provenance.data.nextCursor,
        abort.current.signal,
      );
      setMore((state) =>
        state.key === key ? { ...state, pages: [...state.pages, page], loading: false } : state,
      );
    } catch (error) {
      if (isAbort(error)) return;
      setMore((state) =>
        state.key === key ? { ...state, loading: false, error: failed(error) } : state,
      );
    }
  }, [ref, property, key, provenance, current]);

  return {
    upstream,
    chain,
    provenance,
    loadMore,
    loadingMore: current.loading,
    projectId: projectOf(projectIdHint, upstream),
  };
}

/** The project of a value whose upstream is not otherwise read. */
export function useResolvedProjectId(
  hint: string | null,
  ref: ValueRef | undefined,
): { projectId: string | null; failure: Extract<Load<never>, { status: "error" }> | null } {
  const upstream = useLoad(hint || !ref ? null : refKey(ref), (signal) =>
    fetchValueUpstream(ref as ValueRef, signal),
  );
  return { projectId: projectOf(hint, upstream), failure: upstream?.status === "error" ? upstream : null };
}

/** Entities by id, each projected to `fields`; merged records included. */
export function useValueRecords(
  projectId: string | null,
  entityIds: readonly string[],
  fields: readonly string[],
): Load<ValueRecord[]> | null {
  const key =
    projectId && entityIds.length ? `${projectId}:${entityIds.join(",")}:${fields.join(",")}` : null;
  return useLoad(key, (signal) =>
    fetchValueRecords(projectId as string, [...entityIds], [...fields], signal),
  );
}

/** One entity record, merged or not. */
export function useEntityRecord(entityId: string) {
  return useLoad(entityId, (signal) => fetchEntityRecord(entityId, signal));
}

/** A table row's position and cells, once located; pass a row key only for
 *  a table source. */
export function useSourceRow(tableId: string, rowKey: string | null) {
  return useLoad(rowKey ? `${tableId}:${rowKey}` : null, (signal) =>
    fetchSourceRow(tableId, rowKey as string, signal),
  );
}

/** One value's lineage graph and how many of its reads failed. */
export interface ValueLineage {
  graph: LineageResponse;
  /** The source each chain or table detail that could not be read belongs
   *  to, once per failed read. The graph shows everything else. */
  unread: string[];
}

/** One source per table: a value read from several rows of a table names it once. */
function lineageSources(sources: readonly ValueSource[]): ValueSource[] {
  const seen = new Set<string>();
  return sources.filter((source) => {
    const key = source.kind === "datatable" ? source.id : source.key;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function fulfilled<T>(results: PromiseSettledResult<T>[]): T[] {
  return results.flatMap((result) => (result.status === "fulfilled" ? [result.value] : []));
}

/** The value's lineage graph, once its record's chain and its sources are
 *  read. The chain of each source the record's chain misses, and the mapping
 *  and connector behind each source table, are read alongside. */
export function useValueLineage(
  chain: Load<LineageResponse>,
  sources: readonly ValueSource[] | null,
  projectId: string | null,
): Load<ValueLineage> {
  const record = chain.status === "ready" ? chain.data : null;
  const grouped = useMemo(() => (sources ? lineageSources(sources) : null), [sources]);
  const key =
    record && grouped
      ? `${projectId ?? ""}|${record.origin.kind}:${record.origin.id}|${grouped.map((source) => source.key).join(",")}`
      : null;
  const load = useLoad<ValueLineage>(key, async (signal) => {
    const chainData = record as LineageResponse;
    const list = grouped as ValueSource[];
    const reached = new Set(chainData.nodes.map((node) => lineageNodeKey(node.kind, node.id)));
    const chained = list.filter((source) => !reached.has(lineageNodeKey(source.kind, source.id)));
    const detailed = list.filter((source) => source.kind === "datatable" && projectId !== null);
    const [chains, tables] = await Promise.all([
      Promise.allSettled(
        chained.map((source) =>
          fetchFullUpstream(source.kind as LineageResponse["origin"]["kind"], source.id, signal),
        ),
      ),
      Promise.allSettled(
        detailed.map(async (source) => {
          const table = await fetchTableLineage(projectId as string, source.id, source.mappingId, signal);
          return [source.id, table] as const;
        }),
      ),
    ]);
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return {
      graph: valueLineageGraph({
        chain: chainData,
        sourceChains: fulfilled(chains),
        sources: list,
        tables: new Map(fulfilled(tables)),
        projectId,
      }),
      unread: [
        ...chains.flatMap((result, index) => (result.status === "rejected" ? [chained[index].id] : [])),
        ...tables.flatMap((result, index) => (result.status === "rejected" ? [detailed[index].id] : [])),
      ],
    };
  });
  if (chain.status !== "ready") return chain;
  return load ?? LOADING;
}
