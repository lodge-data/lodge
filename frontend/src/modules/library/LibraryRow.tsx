import type { HTMLAttributes, ReactNode, Ref } from "react";
import { AssetAnnotationSummary } from "@/modules/workspace/AssetAnnotations";
import { IconPlus, IconArrowBackUp, IconArrowUpRight, IconDownload, IconFolderFilled, IconLock, IconPencil, IconShare, IconStar, IconStarFilled, IconTag, IconTrashX } from "@tabler/icons-react";
import { InlineTagPopover } from "./InlineTagPopover";
import { ListColumns, ListRow, SortHeader } from "@/components/ui/data-list";
import { IconAction } from "@/components/ui/icon-action";
import { RowActions, RowMenu } from "@/components/ui/row-actions";
import { useI18n } from "@/lib/i18n";
import type { LibraryItem, LibrarySortDirection, LibrarySortKey } from "./api";
import type { LibraryCommand } from "./LibraryItemMenu";
import {
  formatItemSize,
  formatModified,
  initial,
  isFolderItem,
  kindMeta,
  folderLabel,
  folderPathLabel,
} from "./libraryFormat";
import { supportsTransfer } from "./selection";

/**
 * Shared column template: Name, Owner, Last modified, Size, row actions.
 * Owner and Size give way first on narrow containers, like Drive.
 */
export const LIST_COLUMNS =
  "grid grid-cols-[minmax(0,1fr)_6.5rem_2.75rem] @min-[720px]:grid-cols-[minmax(0,1fr)_10rem_7.5rem_2.75rem] @min-[900px]:grid-cols-[minmax(0,1fr)_11rem_8rem_7rem_2.75rem] @min-[1100px]:grid-cols-[minmax(0,1fr)_14rem_11rem_8rem_7rem_2.75rem]";

export interface RowOwner {
  label: string;
  mine: boolean;
}

export interface RowContext {
  trash: boolean;
  canWrite: boolean;
  projectId?: string;
  onTagsChanged?: () => void;
  owner: (item: LibraryItem) => RowOwner | null;
  command: (item: LibraryItem, command: LibraryCommand) => void;
  /** Selects the item for its own menu before the menu renders. */
  prepareMenu: (item: LibraryItem) => void;
  menu: ReactNode;
}

export function ItemMark({
  item,
  size = 20,
}: {
  item: LibraryItem;
  size?: number;
}) {
  if (isFolderItem(item))
    return (
      <IconFolderFilled
        size={size}
        className="shrink-0 text-muted-foreground/80"
        aria-hidden
      />
    );
  const meta = kindMeta(item);
  return (
    <span
      className={`grid shrink-0 place-items-center ${meta.accentTextClass}`}
    >
      <meta.Icon size={size} aria-hidden />
    </span>
  );
}

function ItemBadges({ item }: { item: LibraryItem }) {
  const { t: i18nT } = useI18n();
  return (
    <>
      {item.item_type === "shortcut" && (
        <IconArrowUpRight
          size={14}
          className="shrink-0 text-muted-foreground"
          aria-label={i18nT("Shortcut")}
        />
      )}
      {item.restricted && (
        <IconLock
          size={14}
          className="shrink-0 text-muted-foreground"
          aria-label={i18nT("Restricted")}
        />
      )}
    </>
  );
}

/** Tags and note in rows: a compact count beside the name on narrow lists,
 * their own column once the list is wide enough. Either opens the full set. */
function ItemAnnotations({
  item,
  place,
}: {
  item: LibraryItem;
  /** "name": beside the name until the Tags column appears; "card": always. */
  place: "name" | "column" | "card";
}) {
  if (!item.asset) return null;
  const className = {
    name: "flex shrink-0 items-center @min-[1100px]:hidden",
    column: "hidden min-w-0 items-center pr-3 @min-[1100px]:flex",
    card: "flex shrink-0 items-center",
  }[place];
  return (
    <span className={className}>
      <AssetAnnotationSummary
        name={item.name}
        tags={item.asset.tags}
        note={item.note}
        maxTags={place === "column" ? 2 : 0}
        singleLine
        tabIndex={-1}
      />
    </span>
  );
}

function LibraryRowMenu({ item, row }: { item: LibraryItem; row: RowContext }) {
  const { t: i18nT } = useI18n();
  return (
    <RowMenu
      label={i18nT("More actions for {name}", { name: item.name })}
      onOpen={() => row.prepareMenu(item)}
    >
      {row.menu}
    </RowMenu>
  );
}

/**
 * Drive's quick actions: present on hover, keyboard focus or selection, so
 * the common commands never need the context menu. A starred item keeps its
 * star visible at rest.
 */
function QuickActions({
  item,
  row,
  selected,
}: {
  item: LibraryItem;
  row: RowContext;
  selected: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <RowActions selected={selected}>
      {row.trash ? (
        row.canWrite && (
          <>
            <IconAction
              rowAction
              label={i18nT("Restore")}
              onClick={() => row.command(item, "restore")}
            >
              <IconArrowBackUp size={18} />
            </IconAction>
            <IconAction
              rowAction
              label={i18nT("Delete forever")}
              onClick={() => row.command(item, "delete")}
            >
              <IconTrashX size={18} />
            </IconAction>
          </>
        )
      ) : (
        <>
          <IconAction
            rowAction
            label={i18nT("Share")}
            onClick={() => row.command(item, "share")}
          >
            <IconShare size={18} />
          </IconAction>
          {supportsTransfer([item], "download") && (
            <IconAction
              rowAction
              label={i18nT("Download")}
              onClick={() => row.command(item, "download")}
            >
              <IconDownload size={18} />
            </IconAction>
          )}
          {row.canWrite && item.asset && (
            <IconAction
              rowAction
              label={i18nT("Tags and note")}
              onClick={() => row.command(item, "annotate")}
            >
              <IconTag size={18} />
            </IconAction>
          )}
          {row.canWrite && item.type !== "published_dataset" && (
            <IconAction
              rowAction
              label={i18nT("Rename")}
              onClick={() => row.command(item, "rename")}
            >
              <IconPencil size={18} />
            </IconAction>
          )}
          <IconAction
            rowAction
            label={
              item.starred
                ? i18nT("Remove from Starred")
                : i18nT("Add to Starred")
            }
            pressed={item.starred}
            onClick={() => row.command(item, "star")}
          >
            {item.starred ? (
              <IconStarFilled size={18} className="text-amber-500" />
            ) : (
              <IconStar size={18} />
            )}
          </IconAction>
        </>
      )}
    </RowActions>
  );
}

function Owner({ owner }: { owner: RowOwner | null }) {
  const { t: i18nT } = useI18n();
  if (!owner) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span
        aria-hidden
        className="grid size-6 shrink-0 place-items-center rounded-full bg-primary/15 text-caption font-medium text-primary"
      >
        {initial(owner.label)}
      </span>
      <span className="truncate">{owner.mine ? i18nT("me") : owner.label}</span>
    </span>
  );
}

/**
 * Rows receive their pointer and drag handlers as ordinary DOM props, so the
 * context-menu trigger that wraps them (``asChild``) can compose its own.
 */
export type ItemDomProps = HTMLAttributes<HTMLDivElement> & {
  ref?: Ref<HTMLDivElement>;
};

export function LibraryListRow({
  item,
  domId,
  itemKey,
  selected,
  focused,
  row,
  height,
  style,
  className,
  ...dom
}: {
  item: LibraryItem;
  domId: string;
  itemKey: string;
  selected: boolean;
  focused: boolean;
  row: RowContext;
  height: number;
} & ItemDomProps) {
  const { t: i18nT } = useI18n();
  const size = formatItemSize(item);
  return (
    <ListRow
      role="gridcell"
      id={domId}
      aria-selected={selected}
      data-library-item={itemKey}
      draggable
      style={{ ...style, height }}
      columns={LIST_COLUMNS}
      selected={selected}
      focused={focused}
      className={className}
      {...dom}
    >
      <span
        data-library-drag-handle
        className="flex w-fit min-w-0 max-w-full items-center gap-3 pr-4"
      >
        <ItemMark item={item} />
        <span className="truncate">
          {folderLabel(item.folder_kind, item.name)}
        </span>
        <ItemAnnotations item={item} place="name" />
        <ItemBadges item={item} />
        {item.starred && (
          <IconStarFilled
            size={14}
            className="shrink-0 text-amber-500"
            aria-label={i18nT("Starred")}
          />
        )}
        {item.path && (
          <span className="hidden min-w-0 truncate text-xs text-muted-foreground @min-[1100px]:inline">
            {folderPathLabel(item.path)}
          </span>
        )}
      </span>
      <span className="hidden min-w-0 items-center @min-[1100px]:flex">
        {row.canWrite &&
        !row.trash &&
        item.asset &&
        row.projectId &&
        row.onTagsChanged ? (
          <InlineTagPopover
            projectId={row.projectId}
            targets={[
              {
                kind: item.asset.kind,
                id: item.asset.id,
                tags: item.asset.tags,
              },
            ]}
            onChanged={row.onTagsChanged}
            trigger={
              <button
                type="button"
                tabIndex={-1}
                aria-label={i18nT("Edit tags for {name}", { name: item.name })}
                data-testid="inline-tag-trigger"
                onClick={(event) => event.stopPropagation()}
                onDoubleClick={(event) => event.stopPropagation()}
                onPointerDown={(event) => event.stopPropagation()}
                className="group/tagcell flex min-h-6 min-w-0 max-w-full items-center gap-1 rounded-md px-1 py-0.5 text-left transition-colors hover:bg-selection-fill focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-selection-border-strong"
              >
                <ItemAnnotations item={item} place="column" />
                {item.asset.tags.length === 0 ? (
                  <span className="inline-flex items-center gap-0.5 text-caption text-muted-foreground opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-within/row:opacity-100">
                    <IconPlus size={12} />
                    {i18nT("Tag")}
                  </span>
                ) : (
                  <span
                    aria-hidden
                    className="inline-flex size-4 shrink-0 items-center justify-center rounded-full text-muted-foreground opacity-0 transition-opacity group-hover/row:opacity-100 group-hover/tagcell:text-foreground"
                  >
                    <IconPlus size={11} />
                  </span>
                )}
              </button>
            }
          />
        ) : (
          <ItemAnnotations item={item} place="column" />
        )}
      </span>
      <span className="hidden min-w-0 text-meta text-muted-foreground @min-[720px]:block">
        {row.trash ? (
          item.days_remaining !== null ? (
            i18nT("{count} days left", { count: item.days_remaining })
          ) : (
            "—"
          )
        ) : (
          <Owner owner={row.owner(item)} />
        )}
      </span>
      <time
        className="truncate text-meta text-muted-foreground"
        dateTime={item.trashed_at ?? item.modified_at}
      >
        {formatModified(item.trashed_at ?? item.modified_at)}
      </time>
      <span className="hidden truncate text-meta text-muted-foreground @min-[900px]:block">
        {size ?? "—"}
      </span>
      <span className="relative flex items-center justify-end">
        <QuickActions item={item} row={row} selected={selected} />
        <LibraryRowMenu item={item} row={row} />
      </span>
    </ListRow>
  );
}

export function LibraryGridCard({
  item,
  domId,
  itemKey,
  selected,
  focused,
  row,
  className,
  ...dom
}: {
  item: LibraryItem;
  domId: string;
  itemKey: string;
  selected: boolean;
  focused: boolean;
  row: RowContext;
} & ItemDomProps) {
  const folder = isFolderItem(item);
  const meta = kindMeta(item);
  const picture = item.asset?.screenshot_url ?? item.asset?.avatar_url ?? null;
  const surface = selected
    ? "bg-surface-active"
    : "bg-surface-raised hover:bg-muted";
  return (
    <div
      role="gridcell"
      id={domId}
      aria-selected={selected}
      data-library-item={itemKey}
      draggable
      className={`${className ?? ""} group/row m-1.5 flex min-w-0 select-none flex-col rounded-xl transition-colors data-[drop=true]:selection-drop ${surface} ${focused ? "group-focus-visible/grid:ring-2 group-focus-visible/grid:ring-ring" : ""} ${folder ? "" : "p-2 pt-1"}`}
      {...dom}
    >
      <div
        className={`flex min-w-0 items-center gap-3 ${folder ? "h-full px-3" : "h-10 px-1"}`}
      >
        <ItemMark item={item} />
        <span className="min-w-0 flex-1 truncate text-sm font-medium">
          {folderLabel(item.folder_kind, item.name)}
        </span>
        <ItemAnnotations item={item} place="card" />
        <ItemBadges item={item} />
        {item.starred && (
          <IconStarFilled size={14} className="shrink-0 text-amber-500" />
        )}
        <LibraryRowMenu item={item} row={row} />
      </div>
      {!folder && (
        <div
          className={`grid min-h-0 flex-1 place-items-center overflow-hidden rounded-lg ${picture ? "bg-background" : meta.accentBgClass}`}
        >
          {picture ? (
            <img
              src={picture}
              alt=""
              loading="lazy"
              className="size-full object-cover object-top"
            />
          ) : (
            <span className={meta.accentTextClass}>
              <meta.Icon size={56} aria-hidden />
            </span>
          )}
        </div>
      )}
    </div>
  );
}

export function LibraryColumns({
  sort,
  direction,
  onSort,
  trash,
}: {
  sort: LibrarySortKey;
  direction: LibrarySortDirection;
  onSort: (sort: LibrarySortKey, direction: LibrarySortDirection) => void;
  trash: boolean;
}) {
  const { t: i18nT } = useI18n();
  const header = (
    key: LibrarySortKey,
    label: string,
    first: LibrarySortDirection = "asc",
  ) => (
    <SortHeader
      data-library-sort={key === "name" ? "" : undefined}
      label={label}
      active={sort === key}
      direction={direction}
      firstDirection={first}
      onSort={(next) => onSort(key, next)}
    />
  );
  return (
    <ListColumns columns={LIST_COLUMNS}>
      <span role="columnheader">{header("name", i18nT("Name"))}</span>
      <span
        role="columnheader"
        className="hidden text-meta text-muted-foreground @min-[1100px]:block"
      >
        {i18nT("Tags")}
      </span>
      <span role="columnheader" className="hidden @min-[720px]:block">
        {trash ? i18nT("Deleted in") : i18nT("Owner")}
      </span>
      <span role="columnheader">
        {header(
          "modified",
          trash ? i18nT("Date trashed") : i18nT("Last modified"),
          "desc",
        )}
      </span>
      <span role="columnheader" className="hidden @min-[900px]:block">
        {header("size", i18nT("File size"), "desc")}
      </span>
      <span aria-hidden />
    </ListColumns>
  );
}
