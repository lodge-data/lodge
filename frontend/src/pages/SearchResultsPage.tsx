import { useOpenAsset } from "@/modules/workspace/useOpenAsset";
import { IconSearch } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { restoreAsset } from "@/modules/workspace/api";
import {
  recordSearchClick,
  searchAssets,
  type AssetSearchHit,
  type AssetSearchResponse,
} from "@/modules/search/api";
import { SearchFacetsSidebar } from "@/modules/search/SearchFacetsSidebar";
import { getSearchAssetKindMeta } from "@/modules/search/searchAssetMeta";
import {
  countActive,
  EMPTY_FILTERS,
  filtersFromSearchParams,
  filtersToSearchParams,
  hasAnyActive,
  type SearchFilters,
} from "@/modules/search/searchFilters";
import { SavedSearchesMenu } from "@/modules/search/SavedSearchesMenu";
import { useSavedSearches } from "@/modules/search/savedSearches";
import { useAuth } from "@/providers/AuthProvider";
import { useI18n } from "@/lib/i18n";

const PAGE_SIZE = 25;
// OpenSearch's default max_result_window is 10_000 and the
// service clamps `from_` accordingly. Cap Next on the client too
// so a user paginating past page 399 (with total > 10k) doesn't
// loop on the clamped last page forever — the button disables.
const MAX_RESULTS_WINDOW = 10_000;

function errMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiRequestError) return e.message || fallback;
  return fallback;
}

export function SearchResultsPage() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { openAsset } = useOpenAsset();
  const [searchParams, setSearchParams] = useSearchParams();
  const initial = useMemo(
    () => filtersFromSearchParams(searchParams),
    // Run once on mount — further updates flow through setSearchParams
    // which triggers the fetch effect below. Parsing on every render
    // would churn filter identity and refetch unnecessarily.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  const [q, setQ] = useState(initial.q);
  const [qCommitted, setQCommitted] = useState(initial.q);
  const [filters, setFilters] = useState<SearchFilters>(initial.filters);
  const [page, setPage] = useState(0);

  // Stash the ?saved_search=<id> param on mount BEFORE the URL-sync
  // effect strips it. The hydration effect below reads from this ref
  // so the timing race (sync effect runs first with empty filters →
  // setSearchParams replaces the URL → param gone) can't lose the
  // landing intent. Cleared after a successful apply so a refresh
  // doesn't re-apply on top of any later edits.
  const pendingSavedSearchIdRef = useRef<string | null>(
    searchParams.get("saved_search"),
  );

  const [response, setResponse] = useState<AssetSearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [restoringIds, setRestoringIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );

  // Sync URL whenever the committed query or filters change so that
  // back/forward + link sharing preserve the full search state.
  useEffect(() => {
    const params = filtersToSearchParams(filters, qCommitted);
    setSearchParams(params, { replace: true });
  }, [qCommitted, filters, setSearchParams]);

  // Fetch whenever committed query / filters / page changes. We do
  // NOT fetch on every keystroke of the input — submitting (Enter)
  // or blurring commits it. That keeps the result list stable
  // while the user is typing and matches the browse-oriented UX
  // of this page (distinct from the cmd-K palette which debounces).
  useEffect(() => {
    const controller = new AbortController();
    const run = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await searchAssets({
          q: qCommitted,
          kinds: filters.kinds,
          projectIds: filters.projectIds,
          ownerIds: filters.ownerIds,
          tags: filters.tags,
          glossaryTerms: filters.glossaryTerms,
          qualityStatuses: filters.qualityStatuses,
          includeArchived: filters.includeArchived,
          size: PAGE_SIZE,
          from: page * PAGE_SIZE,
          signal: controller.signal,
        });
        setResponse(res);
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
        setError(errMessage(e, "Search failed"));
        setResponse(null);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    run();
    return () => controller.abort();
  }, [qCommitted, filters, page]);

  // Reset to first page when the query or filter set changes so the
  // user doesn't stay paginated deep into an empty tail.
  const handleFiltersChange = useCallback((next: SearchFilters) => {
    setFilters(next);
    setPage(0);
  }, []);

  const handleQuerySubmit = useCallback(() => {
    setQCommitted(q.trim());
    setPage(0);
  }, [q]);

  const handleClear = useCallback(() => {
    setFilters(EMPTY_FILTERS);
    setQ("");
    setQCommitted("");
    setPage(0);
  }, []);

  const handleRestore = useCallback(async (hit: AssetSearchHit) => {
    const key = `${hit.kind}:${hit.id}`;
    setRestoringIds((current) => new Set(current).add(key));
    setError(null);
    try {
      await restoreAsset(hit.kind, hit.id);
      setResponse((current) => {
        if (!current) return current;
        return {
          ...current,
          hits: current.hits.map((candidate) =>
            candidate.kind === hit.kind && candidate.id === hit.id
              ? { ...candidate, archived_at: null }
              : candidate,
          ),
        };
      });
    } catch (e) {
      setError(errMessage(e, "Restore failed"));
    } finally {
      setRestoringIds((current) => {
        const next = new Set(current);
        next.delete(key);
        return next;
      });
    }
  }, []);

  const { user } = useAuth();
  const {
    entries: savedSearches,
    loading: savedSearchesLoading,
    error: savedSearchesError,
    mutatingIds: savedSearchesMutatingIds,
    ensureLoaded: ensureSavedSearchesLoaded,
    add: addSaved,
    remove: removeSaved,
    setAlert: setSavedAlert,
  } = useSavedSearches(user?.user_id ?? null, {
    initialLoad: pendingSavedSearchIdRef.current !== null,
  });

  // Hydrate from the ``?saved_search=<id>`` param captured on mount
  // (the URL-sync effect above strips it from the live URL on the
  // first render, so we read from the ref instead). Wait for the
  // saved-search list to finish its first load before deciding the
  // entry doesn't exist — otherwise the empty initial entries[]
  // races the reload() and a real id silently fails to apply.
  //
  // ``savedSearchesError`` gates the consume: if the first load
  // errors (network down) the entries[] is still [] and loading is
  // false. Without this check we'd clear the ref + lose the
  // pending intent so a subsequent successful reload couldn't
  // recover. Holding the ref until a real (non-error) load lands
  // lets the user retry by re-opening the page.
  useEffect(() => {
    const targetId = pendingSavedSearchIdRef.current;
    if (!targetId) return;
    if (savedSearchesLoading) return;
    if (savedSearchesError) return;
    pendingSavedSearchIdRef.current = null;
    const entry = savedSearches.find((e) => e.id === targetId);
    if (!entry) return;
    setQ(entry.q);
    setQCommitted(entry.q);
    setFilters(entry.filters);
    setPage(0);
  }, [savedSearches, savedSearchesLoading, savedSearchesError]);

  const handleSaveCurrent = useCallback(() => {
    const defaultName = qCommitted ? `"${qCommitted}"` : i18nT("Filter set");
    const promptName = window.prompt(i18nT("Name this search"), defaultName);
    if (!promptName) return;
    const trimmed = promptName.trim() || defaultName;
    void addSaved({
      name: trimmed,
      q: qCommitted,
      filters,
    }).then((created) => {
      if (created !== null) return;
      // 409-on-collision (or any other failure) — re-prompt with the
      // user's name pre-filled so the user can adjust + retry without
      // losing the save intent. Without this re-prompt the dropdown
      // closes on outside-click + the error message is silently
      // dismissed; the user has to re-launch the prompt manually.
      const retry = window.prompt(
        i18nT('Couldn\'t save as "{name}". Pick a different name:', {
          name: trimmed,
        }),
        trimmed,
      );
      if (!retry) return;
      void addSaved({
        name: retry.trim() || trimmed,
        q: qCommitted,
        filters,
      });
    });
  }, [qCommitted, filters, addSaved, i18nT]);

  const handleDeleteSaved = useCallback(
    (id: string) => {
      void removeSaved(id);
    },
    [removeSaved],
  );

  const handleToggleAlert = useCallback(
    (id: string, alertEnabled: boolean) => {
      void setSavedAlert(id, alertEnabled);
    },
    [setSavedAlert],
  );

  const handleApplySaved = useCallback(
    (entry: { q: string; filters: SearchFilters }) => {
      setQ(entry.q);
      setQCommitted(entry.q);
      setFilters(entry.filters);
      setPage(0);
    },
    [],
  );

  const handleSavedMenuOpen = useCallback(() => {
    void ensureSavedSearchesLoaded();
  }, [ensureSavedSearchesLoaded]);

  const hits = response?.hits ?? [];
  const total = response?.total ?? 0;
  const facets = response?.facets ?? {};
  const activeFilters = countActive(filters);
  const hasPrev = page > 0;
  const hasNext =
    (page + 1) * PAGE_SIZE < total &&
    (page + 1) * PAGE_SIZE < MAX_RESULTS_WINDOW;

  return (
    <div className="flex h-full min-h-0">
      <SearchFacetsSidebar
        facets={facets}
        filters={filters}
        onFiltersChange={handleFiltersChange}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex shrink-0 items-center gap-3 border-b border-border px-4 py-4 sm:px-6">
          <IconSearch className="h-5 w-5 text-muted-foreground" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleQuerySubmit();
              }
            }}
            onBlur={handleQuerySubmit}
            placeholder={i18nT("Search assets…")}
            className="h-9"
            autoFocus
          />
          {(activeFilters > 0 || qCommitted) && (
            <Button variant="ghost" size="sm" onClick={handleClear}>
              {i18nT("Clear")}
            </Button>
          )}
          <SavedSearchesMenu
            entries={savedSearches}
            onApply={handleApplySaved}
            onSaveCurrent={handleSaveCurrent}
            onDelete={handleDeleteSaved}
            onToggleAlert={handleToggleAlert}
            onOpen={handleSavedMenuOpen}
            disableSave={!qCommitted && !hasAnyActive(filters)}
            errorMessage={savedSearchesError}
            mutatingIds={savedSearchesMutatingIds}
          />
        </header>
        <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6">
          {loading && !response && (
            <div className="py-10 text-center text-sm text-muted-foreground">
              {i18nT("Searching…")}
            </div>
          )}
          {error && (
            <div className="py-10 text-center text-sm text-destructive">
              {error}
            </div>
          )}
          {!loading && !error && hits.length === 0 && (
            <div className="py-10 text-center text-sm text-muted-foreground">
              {qCommitted || activeFilters > 0
                ? i18nT("No matches.")
                : i18nT("Enter a query or pick a facet to start browsing.")}
            </div>
          )}
          {hits.length > 0 && (
            <>
              <div className="mb-3 text-xs text-muted-foreground">
                {i18nT("{count, plural, one {# result} other {# results}}", {
                  count: total,
                })}
              </div>
              <ul className="flex flex-col gap-1">
                {hits.map((hit, idx) => (
                  <ResultRow
                    key={`${hit.kind}:${hit.id}`}
                    hit={hit}
                    restoring={restoringIds.has(`${hit.kind}:${hit.id}`)}
                    onRestore={() => {
                      void handleRestore(hit);
                    }}
                    onOpen={() => {
                      if (!hit.project_id) return;
                      // Fire-and-forget click emission BEFORE
                      // navigation so the POST fires even if the
                      // navigation unmounts this page. ``page``
                      // is 0-indexed; the rank on the wire is
                      // 1-indexed + offset by the page to match
                      // operator intuition (rank 1 = first hit
                      // on the first page).
                      recordSearchClick({
                        q: qCommitted,
                        clicked_kind: hit.kind,
                        clicked_id: hit.id,
                        clicked_rank: page * PAGE_SIZE + idx + 1,
                        project_id: hit.project_id,
                      });
                      openAsset(hit);
                    }}
                  />
                ))}
              </ul>
              {(hasPrev || hasNext) && (
                <div className="mt-4 flex items-center justify-between border-t border-border pt-3 text-sm">
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={!hasPrev || loading}
                    onClick={() => setPage((p) => Math.max(0, p - 1))}
                  >
                    {i18nT("Previous")}
                  </Button>
                  {i18nRich("<tag0> Page {value0} of {value1} </tag0>", {
                    value0: page + 1,
                    value1: Math.max(1, Math.ceil(total / PAGE_SIZE)),
                    tag0: (chunks) => (
                      <span className="text-xs text-muted-foreground">
                        {chunks}
                      </span>
                    ),
                  })}
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={!hasNext || loading}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    {i18nT("Next")}
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

interface ResultRowProps {
  hit: AssetSearchHit;
  restoring: boolean;
  onOpen: () => void;
  onRestore: () => void;
}

function ResultRow({ hit, restoring, onOpen, onRestore }: ResultRowProps) {
  const { t: i18nT } = useI18n();
  const meta = getSearchAssetKindMeta(hit.kind);
  const disabled = !hit.project_id;
  const isArchived = hit.archived_at !== null;
  return (
    <li>
      <div className="flex w-full items-center gap-2 rounded border border-border bg-background px-3 py-2.5 text-sm transition hover:bg-surface-hover">
        <button
          type="button"
          onClick={onOpen}
          disabled={disabled}
          className={`flex min-w-0 flex-1 items-center gap-3 text-left ${
            disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer"
          }`}
        >
          <span
            aria-hidden="true"
            className={`h-2.5 w-2.5 shrink-0 rounded-full ${meta.dotClass}`}
          />
          <div className="flex min-w-0 flex-1 flex-col">
            <span className="truncate font-medium text-foreground">
              {hit.name || i18nT("(untitled)")}
            </span>
            {hit.description && (
              <span className="truncate text-xs text-muted-foreground">
                {hit.description}
              </span>
            )}
            {(hit.tags.length > 0 || hit.glossary_terms.length > 0) && (
              <span className="mt-0.5 flex flex-wrap gap-1 text-caption text-muted-foreground">
                {hit.tags.map((t) => (
                  <span
                    key={`tag-${t}`}
                    className="rounded bg-muted px-1 py-0.5"
                  >
                    {t}
                  </span>
                ))}
                {hit.glossary_terms.map((t) => (
                  <span
                    key={`term-${t}`}
                    className="rounded border border-border px-1 py-0.5"
                  >
                    {t}
                  </span>
                ))}
              </span>
            )}
          </div>
        </button>
        {isArchived && (
          <>
            <span
              data-testid="search-result-archived-badge"
              className="shrink-0 rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-xs text-amber-800"
            >
              {i18nT("Archived")}
            </span>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={restoring}
              onClick={onRestore}
              data-testid="search-result-restore"
              className="h-7 shrink-0 px-2 text-xs"
            >
              {restoring ? i18nT("Restoring...") : i18nT("Restore")}
            </Button>
          </>
        )}
        {meta && (
          <span
            className={`shrink-0 rounded border px-1.5 py-0.5 text-xs ${meta.badgeClass}`}
          >
            {i18nT(meta.displayName)}
          </span>
        )}
      </div>
    </li>
  );
}
