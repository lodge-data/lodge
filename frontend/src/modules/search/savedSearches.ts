import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { SearchFilters } from "./searchFilters";
import type { AssetKind } from "@/modules/workspace/api";

/** One persisted saved search. ``alertEnabled`` opts in to the
 * 5-minute scheduler that fires an in-app notification when the
 * search picks up new matches; ``lastAlertAt`` is the most recent
 * tick that fired (null = never). Both come from the server (PR
 * 9.10b + 9.9). */
export interface SavedSearch {
  id: string;
  name: string;
  q: string;
  filters: SearchFilters;
  alertEnabled: boolean;
  lastAlertAt: string | null;
}

interface SavedSearchListResponse {
  items: SavedSearchApiShape[];
}

// Server-side shape uses snake_case field names; mirror it
// faithfully here so the converter functions below have one
// authoritative source of truth.
interface SavedSearchFiltersApi {
  kinds?: string[];
  project_ids?: string[];
  owner_ids?: string[];
  tags?: string[];
  glossary_terms?: string[];
  quality_statuses?: string[];
  include_archived?: boolean;
}

interface SavedSearchApiShape {
  id: string;
  name: string;
  q: string;
  filters: SavedSearchFiltersApi | null;
  alert_enabled: boolean;
  last_alert_at: string | null;
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((v) => typeof v === "string");
}

/** @internal exported for tests — round-trip is correctness-critical. */
export function _fromApiFiltersForTests(
  raw: SavedSearchFiltersApi | null,
): SearchFilters {
  return fromApiFilters(raw);
}

/** @internal exported for tests — round-trip is correctness-critical. */
export function _toApiFiltersForTests(
  filters: SearchFilters,
): SavedSearchFiltersApi {
  return toApiFilters(filters);
}

function fromApiFilters(raw: SavedSearchFiltersApi | null): SearchFilters {
  // Per-field defaults so a server schema evolution (filters gains
  // a new array field) doesn't silently drop the rest of the entry
  // when the field isn't present yet.
  const obj = raw ?? {};
  return {
    kinds: isStringArray(obj.kinds)
      ? (obj.kinds as SearchFilters["kinds"])
      : [],
    projectIds: isStringArray(obj.project_ids) ? obj.project_ids : [],
    ownerIds: isStringArray(obj.owner_ids) ? obj.owner_ids : [],
    tags: isStringArray(obj.tags) ? obj.tags : [],
    glossaryTerms: isStringArray(obj.glossary_terms) ? obj.glossary_terms : [],
    qualityStatuses: isStringArray(obj.quality_statuses)
      ? (obj.quality_statuses as SearchFilters["qualityStatuses"])
      : [],
    includeArchived: obj.include_archived === true,
  };
}

function toApiFilters(filters: SearchFilters): SavedSearchFiltersApi {
  return {
    kinds: filters.kinds as AssetKind[],
    project_ids: filters.projectIds,
    owner_ids: filters.ownerIds,
    tags: filters.tags,
    glossary_terms: filters.glossaryTerms,
    quality_statuses: filters.qualityStatuses,
    include_archived: filters.includeArchived,
  };
}

function fromApi(row: SavedSearchApiShape): SavedSearch {
  return {
    id: row.id,
    name: row.name,
    q: row.q,
    filters: fromApiFilters(row.filters),
    alertEnabled: row.alert_enabled,
    lastAlertAt: row.last_alert_at,
  };
}

export interface CreateSavedSearchInput {
  name: string;
  q: string;
  filters: SearchFilters;
}

export async function listSavedSearches(): Promise<SavedSearch[]> {
  const res = await apiFetch<SavedSearchListResponse>("/saved-searches");
  return res.items.map(fromApi);
}

export async function createSavedSearch(
  input: CreateSavedSearchInput,
): Promise<SavedSearch> {
  const row = await apiFetch<SavedSearchApiShape>("/saved-searches", {
    method: "POST",
    body: JSON.stringify({
      name: input.name,
      q: input.q,
      filters: toApiFilters(input.filters),
    }),
  });
  return fromApi(row);
}

export async function deleteSavedSearch(id: string): Promise<void> {
  await apiFetch<void>(`/saved-searches/${id}`, { method: "DELETE" });
}

export async function setSavedSearchAlert(
  id: string,
  alertEnabled: boolean,
): Promise<SavedSearch> {
  const row = await apiFetch<SavedSearchApiShape>(`/saved-searches/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ alert_enabled: alertEnabled }),
  });
  return fromApi(row);
}

interface UseSavedSearchesState {
  entries: SavedSearch[];
  loading: boolean;
  loadedUserId: string | null;
  /** ``null`` until the first load completes. After that, an
   * exception during a mutation lands here so the caller can render
   * a banner without losing the optimistic result. */
  error: string | null;
  /** Ids with an in-flight mutation. Used to disable the per-row
   * action buttons in the menu so a double-click can't fire two
   * concurrent PATCH/DELETE requests against the same row — at
   * best the second 404s, at worst two PATCHes race and the
   * intermediate UI flicker confuses the user. */
  mutatingIds: ReadonlySet<string>;
}

function withMutating(
  state: UseSavedSearchesState,
  id: string,
): UseSavedSearchesState {
  const next = new Set(state.mutatingIds);
  next.add(id);
  return { ...state, mutatingIds: next };
}

function withoutMutating(
  state: UseSavedSearchesState,
  id: string,
): UseSavedSearchesState {
  const next = new Set(state.mutatingIds);
  next.delete(id);
  return { ...state, mutatingIds: next };
}

interface UseSavedSearchesOptions {
  initialLoad?: boolean;
}

export function useSavedSearches(
  userId: string | null,
  options: UseSavedSearchesOptions = {},
) {
  const initialLoad = options.initialLoad === true;
  const [state, setState] = useState<UseSavedSearchesState>({
    entries: [],
    loading: initialLoad,
    loadedUserId: null,
    error: null,
    mutatingIds: new Set(),
  });

  const reload = useCallback(async () => {
    if (!userId) {
      setState({
        entries: [],
        loading: false,
        loadedUserId: null,
        error: null,
        mutatingIds: new Set(),
      });
      return;
    }
    setState((s) => ({ ...s, loading: true }));
    try {
      const entries = await listSavedSearches();
      setState((s) => ({
        ...s,
        entries,
        loading: false,
        loadedUserId: userId,
        error: null,
      }));
    } catch (e) {
      const msg =
        e instanceof Error ? e.message : "Failed to load saved searches";
      setState((s) => ({ ...s, loading: false, error: msg }));
    }
  }, [userId]);

  const ensureLoaded = useCallback(async () => {
    if (state.loading) return;
    if (userId && state.loadedUserId === userId && state.error === null) return;
    await reload();
  }, [reload, state.error, state.loadedUserId, state.loading, userId]);

  useEffect(() => {
    if (!initialLoad) return;
    const timer = window.setTimeout(() => {
      void reload();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [initialLoad, reload]);

  const add = useCallback(
    async (input: CreateSavedSearchInput): Promise<SavedSearch | null> => {
      try {
        const created = await createSavedSearch(input);
        setState((s) => ({
          ...s,
          entries: [created, ...s.entries],
          loading: false,
          loadedUserId: userId,
          error: null,
        }));
        return created;
      } catch (e) {
        const msg = e instanceof Error ? e.message : "Failed to save search";
        setState((s) => ({ ...s, error: msg }));
        return null;
      }
    },
    [userId],
  );

  const remove = useCallback(async (id: string): Promise<boolean> => {
    setState((s) => withMutating(s, id));
    try {
      await deleteSavedSearch(id);
      setState((s) => ({
        ...withoutMutating(s, id),
        entries: s.entries.filter((e) => e.id !== id),
        error: null,
      }));
      return true;
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Failed to delete";
      setState((s) => ({ ...withoutMutating(s, id), error: msg }));
      return false;
    }
  }, []);

  const setAlert = useCallback(
    async (id: string, alertEnabled: boolean): Promise<boolean> => {
      setState((s) => withMutating(s, id));
      try {
        const updated = await setSavedSearchAlert(id, alertEnabled);
        setState((s) => ({
          ...withoutMutating(s, id),
          entries: s.entries.map((e) => (e.id === id ? updated : e)),
          error: null,
        }));
        return true;
      } catch (e) {
        const msg = e instanceof Error ? e.message : "Failed to toggle alert";
        setState((s) => ({ ...withoutMutating(s, id), error: msg }));
        return false;
      }
    },
    [],
  );

  return {
    entries: state.entries,
    loading: state.loading,
    error: state.error,
    mutatingIds: state.mutatingIds,
    reload,
    ensureLoaded,
    add,
    remove,
    setAlert,
  };
}
