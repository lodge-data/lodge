import { useVirtualizer } from "@tanstack/react-virtual";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type MouseEvent,
} from "react";
import {
  IconCloudUpload,
  IconFolder,
  IconHistory,
  IconSearch,
  IconStar,
  IconUsers,
  IconTrash,
} from "@tabler/icons-react";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { useI18n } from "@/lib/i18n";
import type { LibraryItem, LibrarySortDirection, LibrarySortKey } from "./api";
import { EmptyState } from "@/components/ui/empty-state";
import { MENU_WIDTH } from "@/components/ui/menu-kit";
import { SkeletonCards, SkeletonRows } from "@/components/ui/skeleton-patterns";
import {
  LibraryColumns,
  LibraryGridCard,
  LibraryListRow,
  type ItemDomProps,
  type RowContext,
} from "./LibraryRow";
import { isFolderItem } from "./libraryFormat";
import { itemKey } from "./selection";
import type { LibraryView } from "./useLibraryData";
import { useLibraryMarquee, type LayoutRow } from "./useLibraryMarquee";

const CARD_WIDTH = 236;
const LABEL_HEIGHT = 44;
const FOLDER_HEIGHT = 60;
const FILE_HEIGHT = 228;

/**
 * Rows are laid out once, so virtual scrolling, marquee hit-testing and
 * keyboard scrolling all agree on where every item sits. In the grid, folders
 * come first as compact tiles and files follow as preview cards, like Drive.
 */
function layout(
  items: LibraryItem[],
  grid: boolean,
  columns: number,
  rowHeight: number,
  hasMore: boolean,
  labels: { folders: string; files: string },
): LayoutRow[] {
  const rows: LayoutRow[] = [];
  const chunk = (start: number, end: number, height: number) => {
    for (let index = start; index < end; index += columns)
      rows.push({
        kind: "items",
        first: index,
        items: items.slice(index, Math.min(index + columns, end)),
        height,
      });
  };
  if (!grid) chunk(0, items.length, rowHeight);
  else {
    let split = 0;
    while (split < items.length && isFolderItem(items[split])) split++;
    const sections = split > 0 && split < items.length;
    if (sections)
      rows.push({ kind: "label", label: labels.folders, height: LABEL_HEIGHT });
    chunk(0, split, FOLDER_HEIGHT);
    if (sections)
      rows.push({ kind: "label", label: labels.files, height: LABEL_HEIGHT });
    chunk(split, items.length, FILE_HEIGHT);
  }
  if (hasMore) rows.push({ kind: "more", height: 44 });
  return rows;
}

function LibraryEmptyState({
  view,
  searching,
  canWrite,
}: {
  view: LibraryView;
  searching: boolean;
  canWrite: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [Icon, title, body] = searching
    ? [
        IconSearch,
        i18nT("No matching results"),
        i18nT("Try another name or remove a filter."),
      ]
    : view === "shared"
      ? [
          IconUsers,
          i18nT("Nothing shared with you yet"),
          i18nT("Items people share with you or your groups appear here."),
        ]
      : view === "starred"
        ? [
            IconStar,
            i18nT("No starred items"),
            i18nT(
              "Star things you want to find quickly. Hover any item and select the star.",
            ),
          ]
        : view === "recent"
          ? [
              IconHistory,
              i18nT("No recent items"),
              i18nT("Items you open appear here."),
            ]
          : view === "trash"
            ? [
                IconTrash,
                i18nT("Trash is empty"),
                i18nT("Items in the trash are deleted forever after 30 days."),
              ]
            : !canWrite
              ? [IconFolder, i18nT("No items"), i18nT("This folder is empty.")]
              : [
                IconCloudUpload,
                i18nT("Drop files here"),
                i18nT("Or use the New button to create or upload."),
              ];
  return (
    <EmptyState variant="page" icon={Icon} title={title} description={body} />
  );
}

function LibrarySkeleton({ grid }: { grid: boolean }) {
  const { t: i18nT } = useI18n();
  const label = i18nT("Loading Library");
  return grid ? (
    <SkeletonCards label={label} />
  ) : (
    <SkeletonRows label={label} />
  );
}

export function LibraryViewport({
  items,
  selected,
  focused,
  grid,
  comfortable,
  loading,
  loadingMore,
  loadError = false,
  hasMore,
  loadMore,
  select,
  setSelected,
  open,
  context,
  menu,
  emptyMenu,
  onDrop,
  dragStart,
  onHoverFolder,
  view,
  searching,
  sort,
  direction,
  onSort,
  row,
}: {
  items: LibraryItem[];
  selected: Set<string>;
  focused: string | null;
  grid: boolean;
  comfortable: boolean;
  loading: boolean;
  loadingMore: boolean;
  loadError?: boolean;
  hasMore: boolean;
  loadMore: () => void;
  select: (
    item: LibraryItem,
    event: Pick<MouseEvent, "shiftKey" | "metaKey" | "ctrlKey">,
  ) => void;
  setSelected: (selection: Set<string>) => void;
  open: (item: LibraryItem) => void;
  context: (item: LibraryItem) => void;
  menu: React.ReactNode;
  emptyMenu: React.ReactNode;
  onDrop: (event: DragEvent, folder?: string) => void;
  dragStart: (event: DragEvent, item: LibraryItem) => void;
  onHoverFolder: (id: string) => void;
  view: LibraryView;
  searching: boolean;
  sort: LibrarySortKey;
  direction: LibrarySortDirection;
  onSort: (sort: LibrarySortKey, direction: LibrarySortDirection) => void;
  row: RowContext;
}) {
  const { t: i18nT } = useI18n();
  const pointerFocus = useRef<string | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const folderHover = useRef<{
    id: string;
    timer: ReturnType<typeof setTimeout>;
  } | null>(null);
  const cancelHover = () => {
    if (folderHover.current) clearTimeout(folderHover.current.timer);
    folderHover.current = null;
  };
  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const resize = new ResizeObserver(([entry]) =>
      setWidth(entry.contentRect.width),
    );
    resize.observe(element);
    return () => resize.disconnect();
  }, []);
  // Both grid sections share one column count, so arrow keys move by a
  // whole visual row in either section.
  const columns = grid ? Math.max(1, Math.floor((width - 24) / CARD_WIDTH)) : 1;
  const rowHeight = comfortable ? 56 : 48;
  const rows = useMemo(
    () =>
      layout(items, grid, columns, rowHeight, hasMore, {
        folders: i18nT("Folders"),
        files: i18nT("Files"),
      }),
    [items, grid, columns, rowHeight, hasMore, i18nT],
  );
  const offsets = useMemo(() => {
    let top = 0;
    return rows.map((entry) => {
      const value = top;
      top += entry.height;
      return value;
    });
  }, [rows]);
  const rowOfItem = useMemo(() => {
    const map = new Map<number, number>();
    rows.forEach((entry, index) => {
      if (entry.kind === "items")
        entry.items.forEach((_, offset) =>
          map.set(entry.first + offset, index),
        );
    });
    return map;
  }, [rows]);
  const virtual = useVirtualizer({
    count: rows.length,
    getScrollElement: () => viewport.current,
    estimateSize: (index) => rows[index]?.height ?? rowHeight,
    overscan: 8,
  });
  useEffect(() => virtual.measure(), [rows, virtual]);
  const visible = virtual.getVirtualItems();
  const last = visible.at(-1)?.index ?? 0;
  useEffect(() => {
    if (hasMore && !loadingMore && !loadError && last >= rows.length - 5)
      loadMore();
  }, [hasMore, loadingMore, loadError, last, rows.length, loadMore]);
  useEffect(() => {
    // Keep partially visible rows still between clicks. Keyboard navigation
    // still reveals the focused item.
    const clicked = pointerFocus.current;
    pointerFocus.current = null;
    if (!focused || focused === clicked) return;
    const index = items.findIndex((item) => itemKey(item) === focused);
    const target = rowOfItem.get(index);
    if (target !== undefined) virtual.scrollToIndex(target, { align: "auto" });
    // A new focus should scroll without reacting to scrolling itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focused, columns, grid]);
  const { box } = useLibraryMarquee({
    viewport,
    grid,
    columns,
    rows,
    offsets,
    selected,
    setSelected,
  });
  useEffect(
    () => () => {
      if (folderHover.current) clearTimeout(folderHover.current.timer);
    },
    [],
  );
  const handlers = (item: LibraryItem): ItemDomProps => {
    const key = itemKey(item);
    const isFolder = item.type === "folder";
    return {
      onClick: (event) => {
        pointerFocus.current = focused === key ? null : key;
        select(item, event);
      },
      onDoubleClick: () => open(item),
      onContextMenu: () => context(item),
      onDragStart: (event) => dragStart(event, item),
      onDragOver: isFolder
        ? (event: DragEvent<HTMLElement>) => {
            event.preventDefault();
            event.stopPropagation();
            event.currentTarget.dataset.drop = "true";
            if (!selected.has(key) && folderHover.current?.id !== item.id) {
              cancelHover();
              folderHover.current = {
                id: item.id,
                timer: setTimeout(() => {
                  folderHover.current = null;
                  onHoverFolder(item.id);
                }, 700),
              };
            }
          }
        : undefined,
      onDragLeave: (event: DragEvent<HTMLElement>) => {
        if (
          event.relatedTarget instanceof Node &&
          event.currentTarget.contains(event.relatedTarget)
        )
          return;
        delete event.currentTarget.dataset.drop;
        cancelHover();
      },
      onDrop: isFolder
        ? (event: DragEvent<HTMLElement>) => {
            delete event.currentTarget.dataset.drop;
            cancelHover();
            onDrop(event, item.id);
          }
        : undefined,
    };
  };
  return (
    // Its own size container: columns appear by the list's actual width,
    // which the details panel and the folder rail both narrow.
    <div className="@container flex min-h-0 min-w-0 flex-1 flex-col">
      {!grid && !loading && items.length > 0 && (
        <LibraryColumns
          sort={sort}
          direction={direction}
          onSort={onSort}
          trash={row.trash}
        />
      )}
      <ContextMenu>
        <ContextMenuTrigger asChild>
          <div
            ref={viewport}
            role="grid"
            aria-label={i18nT("Library items")}
            aria-multiselectable
            aria-activedescendant={
              focused
                ? `library-item-${encodeURIComponent(focused)}`
                : undefined
            }
            data-columns={columns}
            tabIndex={0}
            className={`group/grid relative min-h-0 min-w-0 flex-1 overflow-auto outline-none ${grid ? "px-3" : ""}`}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => onDrop(event)}
          >
            {loading ? (
              <LibrarySkeleton grid={grid} />
            ) : !items.length ? (
              <LibraryEmptyState view={view} searching={searching} canWrite={row.canWrite} />
            ) : (
              <div
                style={{ height: virtual.getTotalSize(), position: "relative" }}
              >
                {visible.map((virtualRow) => {
                  const entry = rows[virtualRow.index];
                  if (!entry) return null;
                  const style = {
                    transform: `translateY(${virtualRow.start}px)`,
                    height: entry.height,
                  };
                  if (entry.kind === "label")
                    return (
                      <div
                        key={virtualRow.key}
                        className="absolute left-0 top-0 flex w-full items-end px-1.5 pb-2 text-sm font-medium text-muted-foreground"
                        style={style}
                      >
                        {entry.label}
                      </div>
                    );
                  if (entry.kind === "more")
                    return (
                      <span
                        key={virtualRow.key}
                        role="status"
                        className="absolute left-0 top-0 flex w-full items-center px-4 text-xs text-muted-foreground"
                        style={style}
                      >
                        {i18nT("Loading more")}
                      </span>
                    );
                  return (
                    <div
                      key={virtualRow.key}
                      role="row"
                      className="absolute left-0 top-0 grid w-full"
                      style={{
                        ...style,
                        gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
                      }}
                    >
                      {entry.items.map((item) => {
                        const key = itemKey(item);
                        const props = {
                          item,
                          domId: `library-item-${encodeURIComponent(key)}`,
                          itemKey: key,
                          selected: selected.has(key),
                          focused: focused === key,
                          row,
                          ...handlers(item),
                        };
                        return (
                          <ContextMenu key={key}>
                            <ContextMenuTrigger asChild>
                              {grid ? (
                                <LibraryGridCard {...props} />
                              ) : (
                                <LibraryListRow
                                  {...props}
                                  height={entry.height}
                                />
                              )}
                            </ContextMenuTrigger>
                            <ContextMenuContent className={MENU_WIDTH}>
                              {menu}
                            </ContextMenuContent>
                          </ContextMenu>
                        );
                      })}
                    </div>
                  );
                })}
              </div>
            )}
            {box && (
              <div
                className="pointer-events-none fixed z-40 selection-marquee"
                style={{
                  left: Math.min(box.x, box.endX),
                  top: Math.min(box.y, box.endY),
                  width: Math.abs(box.x - box.endX),
                  height: Math.abs(box.y - box.endY),
                }}
              />
            )}
          </div>
        </ContextMenuTrigger>
        {emptyMenu ? (
          <ContextMenuContent className={MENU_WIDTH}>
            {emptyMenu}
          </ContextMenuContent>
        ) : null}
      </ContextMenu>
      {!loading && items.length > 0 && (
        <div
          role="status"
          data-library-selection-footer
          className="flex h-8 shrink-0 items-center justify-between border-t px-4 text-xs text-muted-foreground"
        >
          <span>
            {hasMore
              ? i18nT("{count} items loaded", { count: items.length })
              : i18nT("{count} items", { count: items.length })}
          </span>
          {hasMore && (
            <button
              type="button"
              className="rounded px-2 py-1 hover:bg-muted"
              disabled={loadingMore}
              onClick={loadMore}
            >
              {loadingMore
                ? i18nT("Loading…")
                : loadError
                  ? i18nT("Retry loading more")
                  : i18nT("Load more")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
