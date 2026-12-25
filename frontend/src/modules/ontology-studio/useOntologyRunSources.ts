import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import type { ExtractionBatchRead } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type {
  ProjectionRunDetailItem,
  ProjectionRunListItem,
  ProjectionRunsResponse,
} from "@/modules/admin/ontologyProjectionRuns/types";
import { listProjectTabularMaterializationRuns } from "@/modules/tabular-ontology/api";
import { isOntologyRunActive, type OntologyRunSources } from "./ontologyRunModel";

/** Mounted once per project by the workbench's project key. */
export function useOntologyRunSources(projectId: string, refreshSignal: number) {
  const [sources, setSources] = useState<OntologyRunSources>({
    extractions: [], materializations: [], projections: [],
  });
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, boolean>>({});
  const [reloadNonce, setReloadNonce] = useState(0);
  const alive = useRef(false);
  const loaded = useRef(false);
  const inflight = useRef(new Set<string>());
  const terminal = useRef(new Map<string, ProjectionRunListItem>());
  const projectionRevision = useRef(0);

  const reconcile = useCallback((rows: ProjectionRunListItem[]) => rows.map((row) => {
    const known = terminal.current.get(row.id);
    if (known && isOntologyRunActive(row.status)) return known;
    if (row.completed_at || ["completed", "completed_with_errors", "failed", "cancelled", "superseded"].includes(row.status)) {
      terminal.current.set(row.id, row);
    }
    return row;
  }), []);

  const onProjectionDetail = useCallback((detail: ProjectionRunDetailItem) => {
    if (!alive.current || detail.project_id !== projectId) return;
    setSources((current) => ({
      ...current,
      projections: reconcile(current.projections.map((row) => row.id === detail.id ? {
        ...row,
        status: detail.status,
        completed_at: detail.completed_at,
        duration_seconds: detail.duration_seconds,
        counts: detail.counts,
        failure_summary: detail.failure_summary,
        stages_compact: Object.fromEntries(detail.stages.map((stage) => [stage.stage, stage.status])),
      } : row)),
    }));
  }, [projectId, reconcile]);

  const projectionUrl = useCallback((cursor?: string) => {
    const params = new URLSearchParams({ project_id: projectId, limit: "200" });
    if (cursor) params.set("cursor", cursor);
    return `/admin/ontology/projection-runs?${params}`;
  }, [projectId]);

  const load = useCallback((options?: { silent?: boolean }) => {
    if (!projectId || !alive.current) return;
    if (!options?.silent && !loaded.current) setLoading(true);
    setReloadNonce((value) => value + 1);
    const request = <T,>(key: string, fetch: () => Promise<T>, publish: (value: T) => void) => {
      if (inflight.current.has(key)) return;
      inflight.current.add(key);
      void fetch().then((value) => {
        if (!alive.current) return;
        loaded.current = true;
        publish(value);
        setErrors((current) => ({ ...current, [key]: false }));
      }).catch(() => {
        if (alive.current) setErrors((current) => ({ ...current, [key]: true }));
      }).finally(() => {
        inflight.current.delete(key);
        // One slow source must not hide the other successfully loaded rows.
        if (alive.current) setLoading(false);
      });
    };
    request("extractions", () => apiFetch<ExtractionBatchRead[]>(
      `/admin/ontology/extraction-batches?project_id=${encodeURIComponent(projectId)}&limit=200`,
    ), (extractions) => setSources((current) => ({ ...current, extractions })));
    request("materializations", () => listProjectTabularMaterializationRuns(projectId, 100),
      (materializations) => setSources((current) => ({ ...current, materializations })));
    request("projections", () => apiFetch<ProjectionRunsResponse>(projectionUrl()), (page) => {
      projectionRevision.current += 1;
      setSources((current) => ({ ...current, projections: reconcile(page.items) }));
      setNextCursor(page.next_cursor);
    });
  }, [projectId, projectionUrl, reconcile]);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  useEffect(() => { load(); }, [load, refreshSignal]);

  const loadOlder = useCallback(async () => {
    if (!nextCursor || loadingOlder) return;
    const revision = projectionRevision.current;
    setLoadingOlder(true);
    try {
      const page = await apiFetch<ProjectionRunsResponse>(projectionUrl(nextCursor));
      if (!alive.current || revision !== projectionRevision.current) return;
      setSources((current) => ({ ...current, projections: reconcile([
        ...current.projections, ...page.items.filter((row) => !current.projections.some((known) => known.id === row.id)),
      ]) }));
      setNextCursor(page.next_cursor);
      setErrors((current) => ({ ...current, older: false }));
    } catch {
      if (alive.current) setErrors((current) => ({ ...current, older: true }));
    } finally {
      if (alive.current) setLoadingOlder(false);
    }
  }, [loadingOlder, nextCursor, projectionUrl, reconcile]);

  return {
    sources, loading, loadingOlder, nextProjectionCursor: nextCursor, reloadNonce,
    load, loadOlder, onProjectionDetail,
    error: Object.values(errors).some(Boolean)
      ? defineSourceText("Some run types could not be loaded. Refresh to retry.") : null,
  };
}
