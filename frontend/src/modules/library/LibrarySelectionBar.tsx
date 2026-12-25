import type { ReactNode } from "react";
import {
  IconArrowBackUp,
  IconDotsVertical,
  IconDownload,
  IconFolderSymlink,
  IconLink,
  IconShare,
  IconTrash,
  IconTrashX,
} from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { IconAction } from "@/components/ui/icon-action";
import { MENU_WIDTH } from "@/components/ui/menu-kit";
import { ListStatus, SelectionBar } from "@/components/ui/selection-bar";
import { useI18n } from "@/lib/i18n";
import type { LibraryItem, LibrarySortDirection, LibrarySortKey } from "./api";
import type { LibraryCommand } from "./LibraryItemMenu";
import { supportsTransfer } from "./selection";

/**
 * The row under the header: Drive's filter chips at rest, replaced by the
 * selection bar while anything is selected. The live status region also
 * lives here so every action is announced in one place.
 */
export function LibrarySelectionBar({
  message,
  selection,
  itemCount,
  loading,
  hasMore,
  canWrite,
  trash,
  menu,
  tagAction,
  filters,
  grid,
  sort,
  direction,
  onSort,
  onClear,
  onCommand,
}: {
  message: string;
  selection: LibraryItem[];
  itemCount: number;
  loading: boolean;
  hasMore: boolean;
  canWrite: boolean;
  trash: boolean;
  menu: ReactNode;
  tagAction?: ReactNode;
  filters: ReactNode;
  grid: boolean;
  sort: LibrarySortKey;
  direction: LibrarySortDirection;
  onSort: (sort: LibrarySortKey, direction: LibrarySortDirection) => void;
  onClear: () => void;
  onCommand: (command: LibraryCommand) => void;
}) {
  const { t: i18nT } = useI18n();
  const count = selection.length;
  const status =
    message ||
    (count
      ? i18nT("{count} selected", { count })
      : loading
        ? i18nT("Loading Library")
        : hasMore
          ? i18nT("{count} items loaded", { count: itemCount })
          : i18nT("{count} items", { count: itemCount }));
  return (
    <div className="flex h-14 shrink-0 items-center gap-3 px-4">
      {count ? (
        <SelectionBar count={count} onClear={onClear}>
          {trash ? (
            <>
              <IconAction
                size="row"
                label={i18nT("Restore")}
                onClick={() => onCommand("restore")}
                disabled={!canWrite}
              >
                <IconArrowBackUp size={18} />
              </IconAction>
              <IconAction
                size="row"
                label={i18nT("Delete forever")}
                onClick={() => onCommand("delete")}
                disabled={!canWrite}
              >
                <IconTrashX size={18} />
              </IconAction>
            </>
          ) : (
            <>
              <IconAction
                size="row"
                label={i18nT("Share")}
                onClick={() => onCommand("share")}
                disabled={count !== 1}
              >
                <IconShare size={18} />
              </IconAction>
              <IconAction
                size="row"
                label={i18nT("Download")}
                onClick={() => onCommand("download")}
                disabled={!supportsTransfer(selection, "download")}
              >
                <IconDownload size={18} />
              </IconAction>
              {canWrite && (
                <IconAction
                  size="row"
                  label={i18nT("Move to")}
                  onClick={() => onCommand("move")}
                >
                  <IconFolderSymlink size={18} />
                </IconAction>
              )}
              {tagAction}
              <IconAction
                size="row"
                label={i18nT("Copy link")}
                onClick={() => onCommand("copy-link")}
              >
                <IconLink size={18} />
              </IconAction>
              {canWrite && (
                <IconAction
                  size="row"
                  label={i18nT("Move to trash")}
                  onClick={() => onCommand("trash")}
                >
                  <IconTrash size={18} />
                </IconAction>
              )}
            </>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconAction
                data-library-actions
                size="row"
                label={i18nT("More actions")}
              >
                <IconDotsVertical size={18} />
              </IconAction>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className={MENU_WIDTH}>
              {menu}
            </DropdownMenuContent>
          </DropdownMenu>
        </SelectionBar>
      ) : (
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {filters}
          {grid && (
            <select
              data-library-sort
              aria-label={i18nT("Sort Library")}
              value={`${sort}:${direction}`}
              onChange={(event) => {
                const [key, order] = event.target.value.split(":");
                onSort(key as LibrarySortKey, order as LibrarySortDirection);
              }}
              className="ml-auto h-8 shrink-0 rounded-lg border bg-background px-2 text-meta"
            >
              {(
                [
                  ["name:asc", i18nT("Name A–Z")],
                  ["name:desc", i18nT("Name Z–A")],
                  ["modified:desc", i18nT("Last modified")],
                  ["created:desc", i18nT("Newest first")],
                  ["kind:asc", i18nT("Type")],
                  ["size:desc", i18nT("Largest first")],
                ] as const
              ).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      <ListStatus data-library-status="">{status}</ListStatus>
    </div>
  );
}
