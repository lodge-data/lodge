import { useVirtualizer } from "@tanstack/react-virtual";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef } from "react";

import { AssetRow } from "./AssetRow";
import type { AssetDescriptor } from "./api";
import type { LocalizedText } from "@/lib/i18n";
import { selectionKey } from "./format";
import { GroupHeaderSelectAll } from "./GroupHeaderSelectAll";
import type { WorkspaceViewMode } from "./ViewModeToggle";
import { useI18n } from "@/lib/i18n";

const LazyWorkspaceGridRow = lazy(() =>
  import("./WorkspaceGridRow").then((module) => ({
    default: module.WorkspaceGridRow,
  })),
);

/** Row height for the dense list mode. The dense AssetRow targets ~44px
 * (py-1.5 + 36px content), matching the rest of the workbench. */
const LIST_ROW_HEIGHT_ESTIMATE = 44;
/** Card height estimate for the grid mode (4:3 thumbnail + footer).
 * Used only for virtualization geometry; cards naturally measure
 * themselves. */
const GRID_ROW_HEIGHT_ESTIMATE = 240;
/** Section header rendered before each group in grouped mode. */
const SECTION_HEADER_ESTIMATE = 36;

export interface AssetGroup {
  /** Stable identifier used as part of the virtualizer's row key. */
  id: string;
  /** Human-readable section label rendered in the header. */
  label: LocalizedText;
  /** Members of this group, already filtered by the page-level search/sort. */
  assets: AssetDescriptor[];
}

interface VirtualAssetListProps {
  assets: AssetDescriptor[];
  viewMode: WorkspaceViewMode;
  /** When provided and non-empty, render the list partitioned into
   * sections with sticky-ish headers. ``assets`` is still passed for
   * backward-compat (and to drive the keyboard-focus index), but the
   * partition order comes from ``groups``. ``null``/``undefined``
   * preserves the legacy flat-list rendering. */
  groups?: AssetGroup[] | null;
  onOpen?: (asset: AssetDescriptor) => void;
  onInspect?: (asset: AssetDescriptor) => void;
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
  onPin?: (asset: AssetDescriptor) => Promise<void> | void;
  onUnpin?: (asset: AssetDescriptor) => Promise<void> | void;
  onToggleLive?: (asset: AssetDescriptor) => Promise<void> | void;
  isPinned?: (asset: AssetDescriptor) => boolean;
  selection?: Set<string>;
  onToggleSelect?: (asset: AssetDescriptor, shiftKey?: boolean) => void;
  /** Toggles every asset in a group on/off. When every asset in the
   * group is currently selected the toggle clears them; otherwise it
   * adds the missing keys. Omit to hide the per-group checkbox in the
   * section header. */
  onToggleGroupSelect?: (groupAssets: AssetDescriptor[]) => void;
  /** Index of the currently keyboard-focused asset (j/k navigation),
   * or ``null`` when nothing is focused. The list scrolls it into
   * view on change. */
  focusedIndex?: number | null;
  activeAssetKey?: string | null;
  /** Fired when the viewport scrolls past the end of the rendered
   * list — caller fetches the next page. */
  onReachEnd?: () => void;
  /** True while a follow-up page is in flight; gates additional
   * ``onReachEnd`` calls so we don't fire dozens of fetches per
   * scroll-bounce. */
  loadingMore?: boolean;
  /** Whether more pages exist on the server. When false the list
   * renders an "end of results" footer instead of triggering more
   * fetches. */
  hasMore?: boolean;
}

type FlatRow =
  | {
      kind: "header";
      key: string;
      label: LocalizedText;
      count: number;
      /** All assets in this group — used to power the per-group
       * select-all checkbox. */
      groupAssets: AssetDescriptor[];
    }
  | {
      kind: "list-asset";
      key: string;
      asset: AssetDescriptor;
      flatAssetIndex: number;
    }
  | {
      kind: "grid-row";
      key: string;
      assets: AssetDescriptor[];
      firstFlatAssetIndex: number;
    };

export function VirtualAssetList({
  assets,
  viewMode,
  groups,
  onOpen,
  onInspect,
  onRename,
  onDelete,
  onPublish,
  onAddTag,
  onRemoveTag,
  onArchive,
  onRestore,
  onPin,
  onUnpin,
  onToggleLive,
  isPinned,
  selection,
  onToggleSelect,
  onToggleGroupSelect,
  focusedIndex,
  activeAssetKey,
  onReachEnd,
  loadingMore,
  hasMore,
}: VirtualAssetListProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const anySelected = (selection?.size ?? 0) > 0;
  const parentRef = useRef<HTMLDivElement | null>(null);

  // Grid mode bins items into rows of N cards each. The virtualizer
  // operates on rows so big galleries stay smooth. ``columnsPerRow``
  // is read from the container width on each render so resizes
  // pick up automatically.
  const columnsPerRow =
    viewMode === "grid" ? estimateColumns(parentRef.current) : 1;

  const grouped = Array.isArray(groups) && groups.length > 0;

  const flatRows = useMemo<FlatRow[]>(() => {
    if (!grouped) {
      return buildFlatRows(
        [{ id: "__all__", label: "", assets }],
        viewMode,
        columnsPerRow,
        /* renderHeaders */ false,
      );
    }
    return buildFlatRows(groups!, viewMode, columnsPerRow, true);
  }, [grouped, groups, assets, viewMode, columnsPerRow]);

  // The flat-asset-index → flat-row-index map lets keyboard focus
  // (j/k) keep scrolling the right virtualized row into view even
  // when group headers are interleaved with asset rows.
  const flatAssetIndexToRow = useMemo(() => {
    const out = new Map<number, number>();
    flatRows.forEach((row, rowIndex) => {
      if (row.kind === "list-asset") {
        out.set(row.flatAssetIndex, rowIndex);
      } else if (row.kind === "grid-row") {
        for (let i = 0; i < row.assets.length; i++) {
          out.set(row.firstFlatAssetIndex + i, rowIndex);
        }
      }
    });
    return out;
  }, [flatRows]);

  // TanStack Virtual intentionally returns function-bearing objects; this
  // component consumes them directly and does not pass them into memoized code.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: flatRows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: (index) => {
      const row = flatRows[index];
      if (!row) return LIST_ROW_HEIGHT_ESTIMATE;
      if (row.kind === "header") return SECTION_HEADER_ESTIMATE;
      if (row.kind === "grid-row") return GRID_ROW_HEIGHT_ESTIMATE;
      return LIST_ROW_HEIGHT_ESTIMATE;
    },
    overscan: viewMode === "grid" ? 2 : 8,
    getItemKey: (index) => flatRows[index]?.key ?? `idx:${index}`,
  });

  const virtualItems = virtualizer.getVirtualItems();

  const handleScroll = useCallback(() => {
    if (!onReachEnd || !hasMore || loadingMore) return;
    const el = parentRef.current;
    if (!el) return;
    const remaining = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (remaining <= LIST_ROW_HEIGHT_ESTIMATE * 6) onReachEnd();
  }, [onReachEnd, hasMore, loadingMore]);

  // Scroll the keyboard-focused row into view when it changes.
  useEffect(() => {
    if (focusedIndex == null) return;
    const target = flatAssetIndexToRow.get(focusedIndex);
    if (target == null) return;
    virtualizer.scrollToIndex(target, { align: "auto" });
  }, [focusedIndex, virtualizer, flatAssetIndexToRow]);

  return (
    <div
      ref={parentRef}
      className="h-full overflow-auto"
      data-testid="workspace-asset-list"
      onScroll={handleScroll}
    >
      <div
        style={{
          height: virtualizer.getTotalSize(),
          position: "relative",
          width: "100%",
        }}
      >
        {virtualItems.map((vRow) => {
          const row = flatRows[vRow.index];
          if (!row) return null;
          const layoutStyle = {
            position: "absolute" as const,
            top: 0,
            left: 0,
            right: 0,
            transform: `translateY(${vRow.start}px)`,
          };

          if (row.kind === "header") {
            const groupSelected = selection
              ? row.groupAssets.reduce(
                  (n, a) => (selection.has(selectionKey(a)) ? n + 1 : n),
                  0,
                )
              : 0;
            return (
              <div
                key={vRow.key}
                ref={virtualizer.measureElement}
                data-index={vRow.index}
                data-section-header="true"
                data-group-label={i18nT(row.label)}
                style={layoutStyle}
                className="bg-muted/40 text-muted-foreground border-border flex items-center gap-2 border-b px-3 py-2 text-xs font-semibold uppercase tracking-wide"
              >
                {onToggleGroupSelect && onToggleSelect && (
                  <GroupHeaderSelectAll
                    label={i18nT(row.label)}
                    total={row.groupAssets.length}
                    selected={groupSelected}
                    onToggle={() => onToggleGroupSelect(row.groupAssets)}
                  />
                )}
                <span className="truncate">{i18nT(row.label)}</span>
                <span className="text-muted-foreground/80 ml-auto shrink-0 text-caption font-medium normal-case tracking-normal">
                  {groupSelected > 0 && (
                    <span
                      className="text-primary mr-2"
                      data-testid="group-selected-count"
                    >
                      {i18nRich("{value0} selected", { value0: groupSelected })}
                    </span>
                  )}
                  {row.count}
                </span>
              </div>
            );
          }

          if (row.kind === "list-asset") {
            return (
              <div
                key={vRow.key}
                ref={virtualizer.measureElement}
                data-index={vRow.index}
                style={layoutStyle}
                className="border-border border-b"
              >
                <AssetRow
                  asset={row.asset}
                  onClick={onInspect ?? onOpen}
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
                  pinned={isPinned ? isPinned(row.asset) : false}
                  selected={selection?.has(selectionKey(row.asset))}
                  onToggleSelect={onToggleSelect}
                  anySelected={anySelected}
                  focused={focusedIndex === row.flatAssetIndex}
                  active={activeAssetKey === selectionKey(row.asset)}
                />
              </div>
            );
          }

          // grid-row
          return (
            <div
              key={vRow.key}
              ref={virtualizer.measureElement}
              data-index={vRow.index}
              style={layoutStyle}
              className="px-3 pb-3"
              data-grid-row="true"
            >
              <Suspense
                fallback={
                  <GridRowSkeleton
                    columnsPerRow={columnsPerRow}
                    count={row.assets.length}
                  />
                }
              >
                <LazyWorkspaceGridRow
                  assets={row.assets}
                  columnsPerRow={columnsPerRow}
                  firstFlatAssetIndex={row.firstFlatAssetIndex}
                  onOpen={onOpen}
                  onInspect={onInspect}
                  onRename={onRename}
                  onDelete={onDelete}
                  onPublish={onPublish}
                  onArchive={onArchive}
                  onRestore={onRestore}
                  onToggleLive={onToggleLive}
                  selection={selection}
                  onToggleSelect={onToggleSelect}
                  anySelected={anySelected}
                  focusedIndex={focusedIndex}
                  activeAssetKey={activeAssetKey}
                />
              </Suspense>
            </div>
          );
        })}
      </div>
      {/* Infinite-scroll status footer */}
      {assets.length > 0 && (
        <div
          className="text-muted-foreground py-3 text-center text-xs"
          data-testid="workspace-list-footer"
        >
          {loadingMore && hasMore && i18nT("Loading more…")}
          {!loadingMore && !hasMore && i18nT("End of results")}
        </div>
      )}
    </div>
  );
}

function GridRowSkeleton({
  columnsPerRow,
  count,
}: {
  columnsPerRow: number;
  count: number;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="grid gap-3"
      style={{
        gridTemplateColumns: `repeat(${Math.max(columnsPerRow, 1)}, minmax(0, 1fr))`,
      }}
      aria-label={i18nT("Loading asset cards")}
    >
      {Array.from({ length: count }).map((_, index) => (
        <div
          key={index}
          className="border-border bg-card flex min-h-56 flex-col overflow-hidden rounded-md border"
          aria-hidden="true"
        >
          <div className="aspect-[4/3] w-full animate-pulse bg-muted/80" />
          <div className="space-y-2 p-2.5">
            <div className="h-3 w-3/4 animate-pulse rounded bg-muted" />
            <div className="h-3 w-1/2 animate-pulse rounded bg-muted" />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Flatten groups (or a single synthetic "all" group) into the
 * mixed-type row sequence the virtualizer iterates over. The synthetic
 * single-group path is what preserves the pre-grouping flat list
 * rendering when ``groupBy === "none"``. */
function buildFlatRows(
  groups: AssetGroup[],
  viewMode: WorkspaceViewMode,
  columnsPerRow: number,
  renderHeaders: boolean,
): FlatRow[] {
  const out: FlatRow[] = [];
  let flatAssetCursor = 0;
  for (const group of groups) {
    if (renderHeaders) {
      out.push({
        kind: "header",
        key: `header:${group.id}`,
        label: group.label,
        count: group.assets.length,
        groupAssets: group.assets,
      });
    }
    if (viewMode === "list") {
      for (const asset of group.assets) {
        out.push({
          kind: "list-asset",
          key: `asset:${group.id}:${selectionKey(asset)}`,
          asset,
          flatAssetIndex: flatAssetCursor,
        });
        flatAssetCursor += 1;
      }
    } else {
      const cols = Math.max(columnsPerRow, 1);
      for (let i = 0; i < group.assets.length; i += cols) {
        const slice = group.assets.slice(i, i + cols);
        out.push({
          kind: "grid-row",
          key: `gridrow:${group.id}:${i}`,
          assets: slice,
          firstFlatAssetIndex: flatAssetCursor,
        });
        flatAssetCursor += slice.length;
      }
    }
  }
  return out;
}

/** Heuristic column count from the scroll container's width. Returns 3
 * when the ref isn't mounted yet (initial render); the next render
 * after layout will pick the correct count. */
function estimateColumns(el: HTMLElement | null): number {
  if (!el) return 3;
  const w = el.clientWidth;
  if (w < 540) return 2;
  if (w < 820) return 3;
  if (w < 1180) return 4;
  if (w < 1540) return 5;
  return 6;
}
