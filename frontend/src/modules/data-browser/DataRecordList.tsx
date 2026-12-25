import { useEffect, useMemo, useRef, type MouseEvent } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useDensity } from "@/components/ui/density-context";
import { ListRow, ListColumns, SortHeader } from "@/components/ui/data-list";
import { IconArrowUpRight, IconInfoCircle } from "@tabler/icons-react";
import { IconAction } from "@/components/ui/icon-action";
import { RowActions, RowMenu } from "@/components/ui/row-actions";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import type { EntityTypeFacet } from "@/modules/workspace/useWorkspaceEntityFacets";
import type { SortField } from "@/modules/workspace/api";
import { RecordTypeMark } from "./RecordTypeMark";
import { AssetAvatar } from "@/modules/workspace/AssetAvatar";
import {
  useLibraryMarquee,
  type LayoutRow,
} from "@/modules/library/useLibraryMarquee";
import type { AssetDescriptor } from "@/modules/workspace/api";
import { defineText, useI18n } from "@/lib/i18n";

const columns =
  "grid grid-cols-[minmax(0,1fr)_2.75rem] @[500px]/data:grid-cols-[minmax(0,1fr)_140px_2.75rem] @[950px]/data:grid-cols-[minmax(0,1fr)_160px_140px_2.75rem]";
export function DataRecordList({
  records,
  selected,
  setSelected,
  onSelect,
  onOpen,
  loading,
  loadingMore,
  hasMore,
  error,
  onMore,
  types,
  sort,
  direction,
  onSort,
  onDetails,
}: {
  records: AssetDescriptor[];
  selected: Set<string>;
  setSelected: (keys: Set<string>) => void;
  onSelect: (record: AssetDescriptor, event: MouseEvent) => void;
  onOpen: (record: AssetDescriptor) => void;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  error: string;
  onMore: () => void;
  types: EntityTypeFacet[];
  sort: SortField;
  direction: "asc" | "desc";
  onSort: (field: SortField, direction: "asc" | "desc") => void;
  onDetails: (record: AssetDescriptor) => void;
}) {
  const { t } = useI18n();
  const compact = useDensity() === "compact";
  const height = compact ? 32 : 48;
  const typeStyles = useMemo(
    () => new Map(types.map((type) => [type.name, type])),
    [types],
  );
  const viewport = useRef<HTMLDivElement>(null);
  const rows = useMemo<LayoutRow<{ type: "entity"; id: string }>[]>(
    () =>
      records.map((record, index) => ({
        kind: "items",
        first: index,
        items: [{ type: "entity", id: record.id }],
        height,
      })),
    [records, height],
  );
  const offsets = useMemo(
    () => records.map((_, index) => index * height),
    [records, height],
  );
  const virtual = useVirtualizer({
    count: records.length,
    getScrollElement: () => viewport.current,
    estimateSize: () => height,
    overscan: 8,
  });
  const visible = virtual.getVirtualItems();
  const { box } = useLibraryMarquee({
    viewport,
    grid: false,
    columns: 1,
    rows,
    offsets,
    selected,
    setSelected,
  });
  const last = visible.at(-1)?.index ?? -1;
  useEffect(() => {
    if (hasMore && !loadingMore && !error && last >= records.length - 5)
      onMore();
  }, [last, hasMore, loadingMore, error, records.length, onMore]);
  return (
    <div className="ph-no-capture flex min-h-0 min-w-0 flex-1 flex-col">
      <ListColumns columns={columns} className="gap-4">
        <SortHeader
          label={t("Name")}
          active={sort === "name"}
          direction={direction}
          onSort={(order) => onSort("name", order)}
        />
        <span className="hidden @[950px]/data:block">{t(defineText("Kind"))}</span>
        <span className="hidden @[500px]/data:block">
          <SortHeader
            label={t("Last modified")}
            active={sort === "updated_at"}
            direction={direction}
            firstDirection="desc"
            onSort={(order) => onSort("updated_at", order)}
          />
        </span>
        <span />
      </ListColumns>
      <div
        ref={viewport}
        role="grid"
        aria-label={t(defineText("Items"))}
        aria-multiselectable
        tabIndex={0}
        className="group/grid relative min-h-0 flex-1 overflow-auto outline-none"
        onKeyDown={(event) => {
          if (
            (event.target as HTMLElement).closest(
              "button,a,input,select,textarea",
            )
          )
            return;
          if (
            (event.metaKey || event.ctrlKey) &&
            event.key.toLowerCase() === "a"
          ) {
            event.preventDefault();
            setSelected(
              new Set(records.map((record) => `entity:${record.id}`)),
            );
          }
          if (event.key === "Escape") setSelected(new Set());
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            const current = records.findIndex((record) =>
              selected.has(`entity:${record.id}`),
            );
            const index = Math.max(
              0,
              Math.min(
                records.length - 1,
                current + (event.key === "ArrowDown" ? 1 : -1),
              ),
            );
            const record = records[index];
            if (record) {
              setSelected(new Set([`entity:${record.id}`]));
              virtual.scrollToIndex(index, { align: "auto" });
            }
          }
          if (event.key === "Enter" && selected.size === 1) {
            const record = records.find((record) =>
              selected.has(`entity:${record.id}`),
            );
            if (record) onOpen(record);
          }
        }}
      >
        {loading ? (
          <SkeletonRows label={t(defineText("Loading items…"))} />
        ) : !records.length ? (
          <div className="grid h-48 place-items-center text-sm text-muted-foreground">
            {error ? t(defineText("Items could not be loaded")) : t(defineText("No items found"))}
          </div>
        ) : (
          <div style={{ height: virtual.getTotalSize(), position: "relative" }}>
            {visible.map((row) => {
              const record = records[row.index],
                key = `entity:${record.id}`;
              return (
                <ListRow
                  key={record.id}
                  role="row"
                  data-library-item={key}
                  aria-selected={selected.has(key)}
                  columns={columns}
                  selected={selected.has(key)}
                  onClick={(event) => onSelect(record, event)}
                  onDoubleClick={() => onOpen(record)}
                  style={{
                    position: "absolute",
                    left: 0,
                    top: row.start,
                    height,
                    width: "100%",
                  }}
                  className="gap-4"
                >
                  <span
                    role="gridcell"
                    className="flex min-w-0 items-center gap-3"
                  >
                    <RecordTypeMark
                      type={typeStyles.get(record.entity_type ?? "")}
                      icon={record.entity_type_icon}
                    />
                    {record.avatar_url && (
                      <AssetAvatar avatarUrl={record.avatar_url} size={compact ? 24 : 32} />
                    )}
                    <span className="truncate text-sm">{record.name}</span>
                  </span>
                  <span className="hidden truncate text-sm text-muted-foreground @[950px]/data:block">
                    {typeStyles.get(record.entity_type ?? "")?.display_name ||
                      record.entity_type
                        ?.replaceAll("_", " ")
                        .replace(/\b\w/g, (letter) => letter.toUpperCase())}
                  </span>
                  <time
                    className="hidden truncate text-sm text-muted-foreground @[500px]/data:block"
                    dateTime={record.updated_at}
                  >
                    {new Date(record.updated_at).toLocaleDateString()}
                  </time>
                  <span className="relative flex justify-center">
                    <RowActions selected={selected.has(key)}>
                      <IconAction
                        rowAction
                        label={t("Open {name}", { name: record.name })}
                        onClick={() => onOpen(record)}
                      >
                        <IconArrowUpRight size={18} />
                      </IconAction>
                      <IconAction
                        rowAction
                        label={t("View details for {name}", {
                          name: record.name,
                        })}
                        onClick={() => onDetails(record)}
                      >
                        <IconInfoCircle size={18} />
                      </IconAction>
                    </RowActions>
                    <RowMenu
                      label={t("More actions for {name}", {
                        name: record.name,
                      })}
                    >
                      <DropdownMenuItem onSelect={() => onOpen(record)}>
                        {t("Open")}
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => onDetails(record)}>
                        {t("View details")}
                      </DropdownMenuItem>
                    </RowMenu>
                  </span>
                </ListRow>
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
              width: Math.abs(box.endX - box.x),
              height: Math.abs(box.endY - box.y),
            }}
          />
        )}
      </div>
      <div
        className={`flex ${compact ? "h-8" : "h-10"} shrink-0 items-center justify-between gap-3 border-t px-5 text-xs text-muted-foreground`}
      >
        <span>{t(defineText("Items loaded: {count}"), { count: records.length })}</span>
        {error && (
          <span
            role="alert"
            className="min-w-0 flex-1 truncate text-destructive"
          >
            {error}
          </span>
        )}
        {hasMore || error ? (
          <button
            type="button"
            className="shrink-0 rounded px-2 py-1 hover:bg-muted"
            disabled={loadingMore}
            onClick={onMore}
          >
            {loadingMore ? t("Loading…") : error ? t("Retry") : t("Load more")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
