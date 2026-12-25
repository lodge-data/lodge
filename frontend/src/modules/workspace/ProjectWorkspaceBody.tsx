import { lazy, Suspense } from "react";
import {
  ShellAlertTriangleIcon,
  ShellArchiveIcon,
} from "@/components/layout/ShellIcons";
import {
  VirtualAssetList,
  type AssetGroup,
} from "@/modules/workspace/VirtualAssetList";
import type { AssetDescriptor } from "@/modules/workspace/api";
import type { LoadState } from "@/modules/workspace/projectWorkspaceState";
import type { WorkspaceViewMode } from "@/modules/workspace/ViewModeToggle";
import { useI18n } from "@/lib/i18n";

const LazyPinnedSection = lazy(() =>
  import("@/modules/workspace/PinnedSection").then((module) => ({
    default: module.PinnedSection,
  })),
);

export function WorkspaceBody({
  state,
  viewMode,
  groups,
  pinnedAssets,
  isPinned,
  onPin,
  onUnpin,
  onToggleLive,
  onMovePin,
  onOpen,
  onInspect,
  onRename,
  onDelete,
  onPublish,
  onAddTag,
  onRemoveTag,
  onArchive,
  onRestore,
  selection,
  onToggleSelect,
  onToggleGroupSelect,
  focusedIndex,
  activeAssetKey,
  onReachEnd,
  loadingMore,
  hasMore,
}: {
  state: LoadState;
  viewMode: WorkspaceViewMode;
  groups: AssetGroup[] | null;
  pinnedAssets: AssetDescriptor[];
  isPinned: (asset: AssetDescriptor) => boolean;
  onPin?: (asset: AssetDescriptor) => void | Promise<void>;
  onUnpin?: (asset: AssetDescriptor) => void | Promise<void>;
  onToggleLive?: (asset: AssetDescriptor) => Promise<void> | void;
  onMovePin?: (
    asset: AssetDescriptor,
    direction: "up" | "down",
  ) => void | Promise<void>;
  onOpen: (asset: AssetDescriptor) => void;
  onInspect: (asset: AssetDescriptor) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onPublish?: (asset: AssetDescriptor) => void;
  onAddTag?: (
    asset: AssetDescriptor,
    label: string,
    color?: string,
  ) => Promise<void> | void;
  onRemoveTag?: (asset: AssetDescriptor, label: string) => Promise<void> | void;
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  selection: Set<string>;
  onToggleSelect?: (asset: AssetDescriptor, shiftKey?: boolean) => void;
  onToggleGroupSelect?: (groupAssets: AssetDescriptor[]) => void;
  focusedIndex: number | null;
  activeAssetKey: string | null;
  onReachEnd: () => void;
  loadingMore: boolean;
  hasMore: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (state.status === "loading") {
    return <WorkspaceLoadingSkeleton />;
  }

  if (state.status === "error") {
    return (
      <div
        className="bg-destructive/5 text-destructive flex h-full flex-col items-center justify-center gap-2 rounded-md p-6 text-sm"
        data-testid="workspace-error"
      >
        <ShellAlertTriangleIcon className="h-6 w-6" />
        <span>{state.message}</span>
      </div>
    );
  }

  if (state.assets.length === 0) {
    return (
      <div
        className="text-muted-foreground flex h-full flex-col items-center justify-center gap-2 text-center"
        data-testid="workspace-empty"
      >
        <ShellArchiveIcon className="h-8 w-8" />
        <p className="font-medium">{i18nT("Nothing matches these filters.")}</p>
        <p className="text-sm">
          {i18nT("Clear filters or add assets to see results here.")}
        </p>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      {pinnedAssets.length > 0 ? (
        <Suspense fallback={null}>
          <LazyPinnedSection
            pinned={pinnedAssets}
            onOpen={onOpen}
            onUnpin={onUnpin}
            onMove={onMovePin}
          />
        </Suspense>
      ) : null}
      <div className="min-h-0 flex-1">
        <VirtualAssetList
          assets={state.assets}
          viewMode={viewMode}
          groups={groups}
          onOpen={onOpen}
          onInspect={onInspect}
          onRename={onRename}
          onDelete={onDelete}
          onPublish={onPublish}
          onAddTag={onAddTag}
          onRemoveTag={onRemoveTag}
          onArchive={onArchive}
          onRestore={onRestore}
          onPin={onPin}
          onUnpin={onUnpin}
          onToggleLive={onToggleLive}
          isPinned={isPinned}
          selection={selection}
          onToggleSelect={onToggleSelect}
          onToggleGroupSelect={onToggleGroupSelect}
          focusedIndex={focusedIndex}
          activeAssetKey={activeAssetKey}
          onReachEnd={onReachEnd}
          loadingMore={loadingMore}
          hasMore={hasMore}
        />
      </div>
    </div>
  );
}

function WorkspaceLoadingSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="flex h-full flex-col gap-2 p-3"
      data-testid="workspace-loading"
      role="status"
      aria-label={i18nT("Loading workspace assets")}
    >
      {Array.from({ length: 9 }).map((_, index) => (
        <div
          key={index}
          className="grid min-h-14 grid-cols-[2rem_minmax(0,1fr)_7rem] items-center gap-3 border-b border-border/70 px-2"
          aria-hidden="true"
        >
          <div className="size-8 animate-pulse rounded-md border border-border/30 bg-muted/80" />
          <div className="grid gap-2">
            <div className="h-3 w-2/5 animate-pulse rounded-sm border border-border/30 bg-muted/80" />
            <div className="h-3 w-4/5 animate-pulse rounded-sm border border-border/30 bg-muted/80" />
          </div>
          <div className="h-5 w-20 animate-pulse rounded-full border border-border/30 bg-muted/80" />
        </div>
      ))}
    </div>
  );
}
