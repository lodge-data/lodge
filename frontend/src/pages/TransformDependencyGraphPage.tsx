import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { TransformDependencyGraph } from "@/modules/transforms/TransformDependencyGraph";
import {
  fetchDependencyGraph,
  type DependencyGraphResponse,
} from "@/modules/transforms/api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function TransformDependencyGraphPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const includeArchived = searchParams.get("include_archived") === "true";

  // ``graph === null`` is the canonical loading state. Avoids the abort/cancel
  // race where a separate ``loading`` boolean could be left ``true`` if the
  // component unmounts mid-fetch.
  const [graph, setGraph] = useState<DependencyGraphResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setGraph(null);
      setError(null);
    });
    fetchDependencyGraph(projectId, {
      includeArchived,
      signal: controller.signal,
    })
      .then((resp) => {
        if (!cancelled) setGraph(resp);
      })
      .catch((err) => {
        // AbortError on cancelled paths: the next fetch (or
        // unmount) owns the state, drop silently.
        if (cancelled) return;
        if (err?.name === "AbortError") return;
        setError(err?.message ?? defineSourceText("Failed to load dependency graph"));
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [projectId, includeArchived]);

  const loading = graph === null && error === null;

  const toggleArchived = () => {
    const next = new URLSearchParams(searchParams);
    if (includeArchived) next.delete("include_archived");
    else next.set("include_archived", "true");
    setSearchParams(next);
  };

  return (
    <div className="flex h-full flex-col gap-4 p-6">
      <div className="flex items-start justify-between">
        <div className="flex flex-col gap-1">
          <Link
            to={`/projects/${projectId}/transforms`}
            className="text-xs text-muted-foreground hover:underline"
            data-testid="back-to-transforms"
          >
            {i18nT("← All transforms")}
          </Link>
          <h1 className="text-2xl font-semibold">
            {i18nT("Transform dependencies")}
          </h1>
          <p className="text-sm text-muted-foreground">
            {i18nT(
              "Transform-to-transform graph for this project. An edge means the source transform's output feeds the target's inputs.",
            )}
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={includeArchived}
            onChange={toggleArchived}
            data-testid="include-archived-toggle"
          />
          {i18nT("Show archived")}
        </label>
      </div>

      {loading && (
        <div className="flex h-full items-center justify-center text-muted-foreground">
          {i18nT("Loading…")}
        </div>
      )}
      {error && !loading && (
        <div
          className="rounded-md border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive"
          data-testid="dependency-graph-error"
        >
          {error}
        </div>
      )}
      {graph && !loading && !error && graph.nodes.length === 0 && (
        <div
          className="flex h-full flex-col items-center justify-center gap-2 text-muted-foreground"
          data-testid="dependency-graph-empty"
        >
          <p className="text-lg font-medium">
            {i18nT("No transforms in this project yet.")}
          </p>
          <p className="text-sm">
            {i18nT("Author a SQL or Python transform to populate the graph.")}
          </p>
        </div>
      )}
      {graph && !loading && !error && graph.nodes.length > 0 && (
        <TransformDependencyGraph
          graph={graph}
          className="h-full w-full flex-1"
        />
      )}
    </div>
  );
}
