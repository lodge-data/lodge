import type {
  ProjectWorkspaceDialog,
  SourceBoundWorkspaceKind,
} from "@/modules/workspace/projectWorkspaceCreateActions";
import type { NamedCreateAction } from "@/modules/workspace/namedCreate";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { type WorkspaceFilters } from "@/modules/workspace/FilterBar";
import type {
  AssetDescriptor,
  SortDirection,
  SortField,
} from "@/modules/workspace/api";
import { selectionKey } from "@/modules/workspace/format";
import {
  applyGroupToggle,
  applySelectAll,
  applyToggle,
} from "@/modules/workspace/selectionOps";
import {
  type GroupBy,
  type SavedView,
  useSavedViews,
} from "@/modules/workspace/savedViews";
import { useOpenAsset } from "@/modules/workspace/useOpenAsset";
import { useProjectWorkspaceAssetActions } from "@/modules/workspace/useProjectWorkspaceAssetActions";
import { usePinnedAssets } from "@/modules/workspace/usePinnedAssets";
import { LazyBulkActionBar } from "@/modules/workspace/LazyBulkActionBar";
import { WorkspaceBody } from "@/modules/workspace/ProjectWorkspaceBody";
import {
  ProjectWorkspaceFilterRow,
  ProjectWorkspaceHeader,
} from "@/modules/workspace/ProjectWorkspaceChrome";
import { ProjectWorkspaceSidePanels } from "@/modules/workspace/ProjectWorkspaceSidePanels";
import {
  readDirectionFromSearch,
  readFiltersFromSearch,
  readGroupByFromSearch,
  readSortFromSearch,
  writeFiltersToSearch,
} from "@/modules/workspace/projectWorkspaceState";
import { useProjectWorkspaceData } from "@/modules/workspace/useProjectWorkspaceData";
import { useProjectWorkspaceDerivedState } from "@/modules/workspace/useProjectWorkspaceDerivedState";
import { useProjectWorkspaceKeyboardNavigation } from "@/modules/workspace/useProjectWorkspaceKeyboardNavigation";
import { useProjectWorkspaceLiveActions } from "@/modules/workspace/useProjectWorkspaceLiveActions";
import { useWorkspaceViewMode } from "@/modules/workspace/useWorkspaceViewMode";
import { useI18n } from "@/lib/i18n";
import { saveProjectWorkspaceView } from "@/modules/workspace/saveProjectWorkspaceView";
import { projectWorkspaceCapabilityActions } from "@/modules/workspace/projectWorkspaceCapabilityActions";
import { useProjectWorkspaceCreateAction } from "@/modules/workspace/useProjectWorkspaceCreateAction";
import { ProjectLibraryNavigation } from "@/modules/workspace/ProjectLibraryNavigation";
import { ASSET_KINDS_ALLOWLIST } from "@/modules/workspace/projectWorkspaceFilters";

const LazyProjectWorkspaceDialogs = lazy(() =>
  import("@/modules/workspace/ProjectWorkspaceDialogs").then((module) => ({
    default: module.ProjectWorkspaceDialogs,
  })),
);

export function ProjectAssetCatalog() {
  const { t: i18nT } = useI18n();
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const { activeProjectId } = useActiveProject();
  const projectId = routeProjectId ?? activeProjectId ?? undefined;
  const entitlements = useProjectEntitlements(projectId);
  const canWrite = entitlements.has("asset.write.content");
  const canPublish = entitlements.has("publication.create");

  const { openAsset, openAssetInfo } = useOpenAsset();
  const [nameTarget, setNameTarget] = useState<NamedCreateAction | null>(null);
  const [openDialog, setOpenDialog] = useState<ProjectWorkspaceDialog | null>(
    null,
  );
  const [pickTarget, setPickTarget] = useState<SourceBoundWorkspaceKind | null>(
    null,
  );
  const [selection, setSelection] = useState<Set<string>>(() => new Set());
  const [viewMode, setViewMode] = useWorkspaceViewMode();

  const selectionAnchorRef = useRef<string | null>(null);
  const displayOrderRef = useRef<AssetDescriptor[]>([]);

  const toggleSelect = useCallback(
    (asset: AssetDescriptor, shiftKey?: boolean) => {
      setSelection((prev) => {
        const result = applyToggle(
          prev,
          asset,
          !!shiftKey,
          selectionAnchorRef.current,
          displayOrderRef.current,
        );
        selectionAnchorRef.current = result.anchor;
        return result.selection;
      });
    },
    [],
  );

  const clearSelection = useCallback(() => {
    setSelection(new Set());
    selectionAnchorRef.current = null;
  }, []);

  const selectAllVisible = useCallback(() => {
    const result = applySelectAll(displayOrderRef.current);
    if (result.selection.size === 0) return;
    setSelection(result.selection);
    selectionAnchorRef.current = result.anchor;
  }, []);

  const toggleGroupSelect = useCallback((groupAssets: AssetDescriptor[]) => {
    setSelection((prev) => applyGroupToggle(prev, groupAssets));
  }, []);

  const savedViews = useSavedViews(projectId, { enabled: false });

  const [searchParams, setSearchParams] = useSearchParams();
  const searchParamsKey = searchParams.toString();
  const filters = useMemo(
    () => readFiltersFromSearch(searchParams),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [searchParamsKey],
  );
  const queryText = searchParams.get("q") ?? "";
  const effectiveKinds = useMemo(
    () => (filters.kinds.length ? filters.kinds : [...ASSET_KINDS_ALLOWLIST]),
    [filters.kinds],
  );
  const sort: SortField = readSortFromSearch(searchParams);
  const direction: SortDirection = readDirectionFromSearch(searchParams);
  const groupBy: GroupBy = readGroupByFromSearch(searchParams);

  const [focusedIndex, setFocusedIndex] = useState<number | null>(null);
  const [activeAssetKey, setActiveAssetKey] = useState<string | null>(null);

  const resetFocusedIndex = useCallback(() => setFocusedIndex(null), []);
  const { state, setState, loadingMore, fetchNextPage, reload } =
    useProjectWorkspaceData({
      projectId,
      effectiveKinds,
      filters,
      queryText,
      sort,
      direction,
      onFirstPageLoad: resetFocusedIndex,
    });
  const pins = usePinnedAssets(projectId, {
    enabled: state.status === "ready",
    defer: true,
  });

  const totalLoaded = state.status === "ready" ? state.assets.length : 0;
  const totalAvailable = state.status === "ready" ? state.data.total : 0;
  const totalExact = state.status === "ready" ? state.data.total_exact : false;
  const hasMore = state.status === "ready" && totalLoaded < totalAvailable;

  const updateFilters = useCallback(
    (next: WorkspaceFilters) => {
      setSearchParams((prev) => writeFiltersToSearch(next, prev), {
        replace: true,
      });
    },
    [setSearchParams],
  );

  const updateSort = useCallback(
    (nextSort: SortField, nextDirection: SortDirection) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set("sort", nextSort);
          next.set("direction", nextDirection);
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const updateQuery = useCallback(
    (q: string) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (q) next.set("q", q);
          else next.delete("q");
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const updateGroupBy = useCallback(
    (next: GroupBy) => {
      setSearchParams(
        (prev) => {
          const params = new URLSearchParams(prev);
          if (next === "none") params.delete("groupBy");
          else params.set("groupBy", next);
          return params;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const applySavedView = useCallback(
    (view: SavedView) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams();
          const q = prev.get("q");
          if (q) next.set("q", q);
          for (const k of view.kinds) next.append("kind", k);
          if (view.freshness) next.set("freshness", view.freshness);
          for (const status of view.qualityStatuses ?? []) {
            next.append("quality_status", status);
          }
          if (view.ownerId) next.set("owner_id", view.ownerId);
          for (const t of view.tags) next.append("tag", t);
          if (view.includeArchived) next.set("include_archived", "true");
          if (view.allStrata) next.set("all_strata", "true");
          if (view.liveOnly) next.set("live", "true");
          for (const type of view.entityTypes ?? []) {
            next.append("entity_type", type);
          }
          for (const prop of view.propFilters ?? []) next.append("prop", prop);
          next.set("sort", view.sort);
          next.set("direction", view.direction);
          if (view.groupBy && view.groupBy !== "none") {
            next.set("groupBy", view.groupBy);
          }
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const saveCurrentView = useCallback(
    () =>
      saveProjectWorkspaceView({
        savedViews,
        filters,
        sort,
        direction,
        groupBy,
        promptLabel: i18nT("Name this view"),
        successMessage: i18nT("View saved"),
        errorMessage: i18nT("Failed to save view"),
      }),
    [savedViews, filters, sort, direction, groupBy, i18nT],
  );

  const {
    renameTarget,
    setRenameTarget,
    publishTarget,
    setPublishTarget,
    bulkDeleting,
    bulkDeletable,
    bulkArchiving,
    bulkArchivable,
    bulkActionStatus,
    handleRename,
    handlePublish,
    handleDelete,
    handleBulkDelete,
    handleBulkArchive,
    handleAddTag,
    handleRemoveTag,
    handleArchive,
    handleRestore,
  } = useProjectWorkspaceAssetActions({
    state,
    setState,
    selection,
    clearSelection,
    reload,
  });

  const handleOpenAsset = openAsset;
  const handleInspectAsset = useCallback((asset: AssetDescriptor) => {
    setActiveAssetKey(selectionKey(asset));
  }, []);

  const handleToggleLive = useProjectWorkspaceLiveActions({ reload, setState });

  const handleCreateClick = useProjectWorkspaceCreateAction({
    projectId,
    setNameTarget,
    setOpenDialog,
    setPickTarget,
  });

  const { owners, stateFacets, groups, displayOrder, activeAsset } =
    useProjectWorkspaceDerivedState({
      state,
      groupBy,
      projectId: projectId ?? null,
      activeAssetKey,
      setActiveAssetKey,
    });

  useEffect(() => {
    displayOrderRef.current = displayOrder;
  }, [displayOrder]);

  useEffect(() => {
    const anchor = selectionAnchorRef.current;
    if (!anchor) return;
    const present = displayOrder.some((a) => selectionKey(a) === anchor);
    if (!present) selectionAnchorRef.current = null;
  }, [displayOrder]);

  useProjectWorkspaceKeyboardNavigation({
    ready: state.status === "ready",
    displayOrder,
    focusedIndex,
    activeAssetKey,
    selectionSize: selection.size,
    onOpenAsset: handleOpenAsset,
    onToggleSelect: toggleSelect,
    onSelectAllVisible: selectAllVisible,
    onClearSelection: clearSelection,
    setFocusedIndex,
    setActiveAssetKey,
    setSelection,
    setSelectionAnchor: (key) => {
      selectionAnchorRef.current ??= key;
    },
    setViewMode,
  });
  const hasActiveDialog = Boolean(
    renameTarget || publishTarget || nameTarget || openDialog || pickTarget,
  );
  const { mutationActions, inspectorMutationActions } =
    projectWorkspaceCapabilityActions({
      canWrite,
      pin: (asset) => pins.pin({ kind: asset.kind, id: asset.id }),
      unpin: (asset) => pins.unpin({ kind: asset.kind, id: asset.id }),
      movePin: (asset, direction) =>
        pins.move({ kind: asset.kind, id: asset.id }, direction),
      rename: handleRename,
      remove: handleDelete,
      addTag: handleAddTag,
      removeTag: handleRemoveTag,
      archive: handleArchive,
      restore: handleRestore,
      toggleLive: handleToggleLive,
      toggleSelect,
      toggleGroupSelect,
    });

  return (
    <div className="flex h-full min-h-0 flex-col">
      <ProjectWorkspaceHeader
        queryText={queryText}
        onQueryChange={updateQuery}
        loaded={totalLoaded}
        total={totalAvailable}
        totalExact={totalExact}
        ready={state.status === "ready"}
        refreshing={state.status === "ready" && Boolean(state.refreshing)}
        onCreate={canWrite ? handleCreateClick : undefined}
        savedViews={savedViews.views}
        onOpenSavedViews={() => void savedViews.refresh()}
        onApplySavedView={applySavedView}
        onSaveCurrentView={saveCurrentView}
        onDeleteSavedView={(id) => void savedViews.remove(id)}
        groupBy={groupBy}
        onGroupByChange={updateGroupBy}
        viewMode={viewMode}
        onViewModeChange={setViewMode}
        onReload={reload}
      />
      {state.status === "ready" && state.data.search_degraded && (
        <div
          className="border-b border-amber-300/60 bg-amber-50 px-3 py-1.5 text-xs text-amber-900"
          role="status"
        >
          {state.data.search_warning ??
            i18nT("Search index unavailable; showing exact name matches only.")}
        </div>
      )}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {state.status === "ready" && (
          <ProjectLibraryNavigation
            onFolders={() =>
              setSearchParams((previous) => {
                const next = new URLSearchParams(previous);
                next.delete("library_view");
                return next;
              })
            }
            projectId={projectId}
            filters={filters}
            onChange={updateFilters}
          />
        )}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {state.status === "ready" && (
            <ProjectWorkspaceFilterRow
              projectId={projectId}
              filters={filters}
              facets={stateFacets}
              owners={owners}
              sort={sort}
              direction={direction}
              onFiltersChange={updateFilters}
              onSortChange={updateSort}
            />
          )}
          {canWrite && selection.size > 0 && (
            <LazyBulkActionBar
              selectedCount={selection.size}
              visibleCount={displayOrder.length}
              deletableCount={bulkDeletable.length}
              archivableCount={bulkArchivable.length}
              onSelectAll={selectAllVisible}
              onClear={clearSelection}
              onDelete={handleBulkDelete}
              onArchive={handleBulkArchive}
              status={bulkActionStatus}
              disabled={bulkDeleting || bulkArchiving}
            />
          )}
          <div className="min-h-0 flex-1 overflow-hidden">
            <WorkspaceBody
              state={state}
              viewMode={viewMode}
              groups={groups}
              pinnedAssets={pins.pinned}
              isPinned={(asset) => pins.isPinned(asset)}
              {...mutationActions}
              onOpen={handleOpenAsset}
              onInspect={handleInspectAsset}
              onPublish={canPublish ? handlePublish : undefined}
              selection={selection}
              focusedIndex={focusedIndex}
              activeAssetKey={activeAssetKey}
              onReachEnd={fetchNextPage}
              loadingMore={loadingMore}
              hasMore={hasMore}
            />
          </div>
        </div>
        {state.status === "ready" && (
          <ProjectWorkspaceSidePanels
            projectId={projectId}
            tagFacets={state.data.tag_facets}
            selectedTags={filters.tags}
            onToggleTag={(label) => {
              const nextTags = filters.tags.includes(label)
                ? filters.tags.filter((tag) => tag !== label)
                : [...filters.tags, label];
              updateFilters({ ...filters, tags: nextTags });
            }}
            activeAsset={activeAsset}
            pinned={activeAsset ? pins.isPinned(activeAsset) : false}
            onCloseAsset={() => setActiveAssetKey(null)}
            onOpen={handleOpenAsset}
            onInfo={openAssetInfo}
            {...inspectorMutationActions}
          />
        )}
      </div>
      {hasActiveDialog && (
        <Suspense fallback={null}>
          <LazyProjectWorkspaceDialogs
            projectId={projectId}
            renameTarget={renameTarget}
            setRenameTarget={setRenameTarget}
            publishTarget={publishTarget}
            setPublishTarget={setPublishTarget}
            nameTarget={nameTarget}
            setNameTarget={setNameTarget}
            openDialog={openDialog}
            setOpenDialog={setOpenDialog}
            pickTarget={pickTarget}
            setPickTarget={setPickTarget}
            reload={reload}
          />
        </Suspense>
      )}
    </div>
  );
}
