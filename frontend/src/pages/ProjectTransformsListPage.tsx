import { lazy, Suspense, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  IconArchive,
  IconChartBar,
  IconPlus,
  IconSparkles,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  fetchProjectTransforms,
  type TransformSummary,
} from "@/modules/transforms/api";
import { getTransformKindLogo } from "@/modules/workspace/runtimeLogos";
import {
  preloadProjectTransforms,
  TRANSFORMS_PAGE_SIZE,
} from "./projectTransformsPreload";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

const LazyTransformTemplateBrowser = lazy(() =>
  import("@/modules/transforms/TransformTemplateBrowser").then((module) => ({
    default: module.TransformTemplateBrowser,
  })),
);

/** Project-level transforms list. Entry point into the
 * per-transform detail page (versions / approvals)
 * and into the dep-graph + new-filter pages. */
export function ProjectTransformsListPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();

  const [transforms, setTransforms] = useState<TransformSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [templateBrowserOpen, setTemplateBrowserOpen] = useState(false);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setTransforms(null);
      setError(null);
    });
    preloadProjectTransforms(projectId, includeArchived)
      .then((rows) => {
        if (!cancelled) {
          setTransforms(rows);
          setHasMore(rows.length === TRANSFORMS_PAGE_SIZE);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        if (err?.name === "AbortError") return;
        setError(err?.message ?? defineSourceText("Failed to load transforms"));
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, includeArchived]);

  if (!projectId) {
    return (
      <div className="p-6 text-destructive">
        {i18nT("No project id in the URL.")}
      </div>
    );
  }

  const loadMore = () => {
    if (!projectId || !transforms || loadingMore || !hasMore) return;
    const controller = new AbortController();
    setLoadingMore(true);
    fetchProjectTransforms(projectId, {
      signal: controller.signal,
      includeArchived,
      includeSource: false,
      limit: TRANSFORMS_PAGE_SIZE,
      offset: transforms.length,
    })
      .then((rows) => {
        setTransforms((current) => {
          if (!current) return rows;
          const seen = new Set(current.map((row) => row.id));
          return [...current, ...rows.filter((row) => !seen.has(row.id))];
        });
        setHasMore(rows.length === TRANSFORMS_PAGE_SIZE);
      })
      .catch((err) => {
        setError(
          err?.message ?? defineSourceText("Failed to load more transforms"),
        );
      })
      .finally(() => setLoadingMore(false));
  };

  return (
    <div className="flex min-w-0 flex-col gap-3 p-3">
      <header className="flex min-w-0 items-center gap-2 border-b pb-2">
        <span className="min-w-0 flex-1 text-xs text-muted-foreground">
          {transforms
            ? i18nT("{count, plural, one {# transform loaded} other {# transforms loaded}}", { count: transforms.length })
            : i18nT("Transforms")}
        </span>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={i18nT("Show archived")}
              aria-pressed={includeArchived}
              onClick={() => setIncludeArchived((value) => !value)}
              data-testid="transforms-show-archived"
            >
              <IconArchive className="size-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("Show archived")}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={i18nT("Browse templates")}
              onClick={() => setTemplateBrowserOpen(true)}
              data-testid="browse-templates-btn"
            >
              <IconSparkles className="size-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("Browse templates")}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button asChild variant="ghost" size="icon-sm">
              <Link
                to={`/projects/${projectId}/transforms/graph`}
                aria-label={i18nT("Dependency graph")}
                data-testid="dep-graph-link"
              >
                <IconChartBar className="size-4" />
              </Link>
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("Dependency graph")}</TooltipContent>
        </Tooltip>
        <Button asChild size="sm">
          <Link
            to={`/projects/${projectId}/transforms/new-filter`}
            data-testid="new-filter-link"
          >
            <IconPlus className="size-3.5" />
            {i18nT("New filter transform")}
          </Link>
        </Button>
      </header>

      {error && (
        <div
          className="rounded border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive"
          data-testid="transforms-error"
        >
          {error}
        </div>
      )}

      {transforms === null && !error && (
        <div className="text-muted-foreground">
          {i18nT("Loading transforms…")}
        </div>
      )}

      {transforms && transforms.length === 0 && (
        <div
          className="py-8 text-center text-sm text-muted-foreground"
          data-testid="transforms-empty"
        >
          <p>{i18nT("No transforms yet.")}</p>
          <button
            type="button"
            className="mt-2 text-xs font-medium underline underline-offset-4 hover:text-foreground"
            onClick={() => setTemplateBrowserOpen(true)}
            data-testid="browse-templates-empty-btn"
          >
            {i18nT("Browse templates")}
          </button>
        </div>
      )}

      {transforms && transforms.length > 0 && (
        <>
          <ul className="divide-y divide-border" data-testid="transforms-list">
            {transforms.map((t) => (
              <TransformListRow
                key={t.id}
                transform={t}
                projectId={projectId}
              />
            ))}
          </ul>
          {hasMore && (
            <button
              type="button"
              onClick={loadMore}
              disabled={loadingMore}
              className="self-center rounded border px-3 py-1.5 text-xs font-medium hover:bg-secondary disabled:opacity-60"
              data-testid="transforms-load-more"
            >
              {loadingMore ? i18nT("Loading…") : i18nT("Load more")}
            </button>
          )}
        </>
      )}

      {templateBrowserOpen ? (
        <Suspense fallback={null}>
          <LazyTransformTemplateBrowser
            projectId={projectId}
            open={templateBrowserOpen}
            onOpenChange={setTemplateBrowserOpen}
          />
        </Suspense>
      ) : null}
    </div>
  );
}

function TransformListRow({
  transform,
  projectId,
}: {
  transform: TransformSummary;
  projectId: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <li className="min-w-0 py-2 hover:bg-surface-hover">
      <Link
        to={`/projects/${projectId}/transforms/${transform.id}`}
        className="flex items-center justify-between gap-4"
        data-testid="transform-row"
        data-transform-id={transform.id}
      >
        <div className="flex min-w-0 items-center gap-3">
          {renderTransformRuntimeLogo(transform.kind)}
          <div className="flex min-w-0 flex-col gap-1">
            <div className="flex items-center gap-2">
              <span className="rounded bg-secondary px-2 py-0.5 text-caption font-medium uppercase">
                {transform.kind}
              </span>
              <span className="font-medium">{transform.display_name}</span>
              {transform.published_version_id && (
                <span
                  className="rounded bg-emerald-500/10 px-2 py-0.5 text-caption font-medium text-emerald-600 dark:text-emerald-400"
                  title={i18nT(
                    "A version of this transform is approved as production",
                  )}
                >
                  {i18nT("published")}
                </span>
              )}
              {transform.archived_at && (
                <span
                  className="rounded bg-muted px-2 py-0.5 text-caption font-medium text-muted-foreground"
                  title={i18nT("Archived {value0}", {
                    value0: new Date(transform.archived_at).toLocaleString(
                      getActiveLocale(),
                    ),
                  })}
                >
                  {i18nT("archived")}
                </span>
              )}
            </div>
            {transform.description && (
              <span className="text-xs text-muted-foreground line-clamp-1">
                {transform.description}
              </span>
            )}
            <div className="text-caption text-muted-foreground">
              {transform.last_run_at
                ? i18nT("last run {value0}", {
                    value0: new Date(transform.last_run_at).toLocaleString(
                      getActiveLocale(),
                    ),
                  })
                : i18nT("never run")}
              {transform.schedule_cron &&
                i18nT("· scheduled ({value0})", {
                  value0: transform.schedule_cron,
                })}
            </div>
          </div>
        </div>
        <span className="text-xs text-muted-foreground">→</span>
      </Link>
    </li>
  );
}

function renderTransformRuntimeLogo(kind: string) {
  const TransformKindLogo = getTransformKindLogo(kind);
  const className = "h-5 w-5 shrink-0";
  return <TransformKindLogo className={className} aria-hidden />;
}
