import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { formatSize } from "@/modules/workspace/format";
import type { AssetKind } from "@/modules/workspace/api";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";
import type { FolderKind, FolderPath, LibraryItem } from "./api";

/** The kind whose name, mark and colour represent an item (a shortcut shows its target's). */
export function itemKind(item: LibraryItem): string {
  return item.shortcut?.type ?? item.type;
}

export function isFolderItem(item: LibraryItem): boolean {
  return itemKind(item) === "folder";
}

export function kindMeta(item: LibraryItem) {
  return getAssetKindMeta(itemKind(item) as AssetKind);
}

/**
 * Drive's "Last modified" column: the time today, the month and day this
 * year, and the full date otherwise.
 */
export function formatModified(value: string, now = new Date()): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const locale = getActiveLocale();
  if (date.toDateString() === now.toDateString())
    return date.toLocaleTimeString(locale, {
      hour: "numeric",
      minute: "2-digit",
    });
  if (date.getFullYear() === now.getFullYear())
    return date.toLocaleDateString(locale, { month: "short", day: "numeric" });
  return date.toLocaleDateString(locale, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatItemSize(item: LibraryItem): string | null {
  const asset = item.asset;
  if (!asset || asset.size_metric === null || asset.size_metric === undefined)
    return null;
  return formatSize(asset.kind, asset.size_metric);
}

/** First letter of a person's name for the owner avatar. */
export function initial(name: string): string {
  return (name.trim()[0] ?? "?").toUpperCase();
}

export interface LibraryFilterState {
  kind: string | null;
  owner: string | null;
  modified: ModifiedRange | null;
}

export type ModifiedRange = "today" | "week" | "month" | "year" | "last-year";

/** Drive's "Modified" ranges as an inclusive after/exclusive before pair. */
export function modifiedBounds(range: ModifiedRange, now = new Date()) {
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const minus = (days: number) => new Date(day.getTime() - days * 86_400_000);
  switch (range) {
    case "today":
      return { after: day.toISOString(), before: undefined };
    case "week":
      return { after: minus(7).toISOString(), before: undefined };
    case "month":
      return { after: minus(30).toISOString(), before: undefined };
    case "year":
      return {
        after: new Date(now.getFullYear(), 0, 1).toISOString(),
        before: undefined,
      };
    case "last-year":
      return {
        after: new Date(now.getFullYear() - 1, 0, 1).toISOString(),
        before: new Date(now.getFullYear(), 0, 1).toISOString(),
      };
  }
}

const MAC =
  typeof navigator !== "undefined" &&
  /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/**
 * Keyboard hints shown beside menu commands. Key names are not translated;
 * the modifier follows the person's platform, as Drive's menus do.
 */
export const LIBRARY_SHORTCUTS = {
  open: "Enter",
  rename: "F2",
  trash: MAC ? "⌫" : "Del",
  cut: MAC ? "⌘X" : "Ctrl+X",
  copy: MAC ? "⌘C" : "Ctrl+C",
  paste: MAC ? "⌘V" : "Ctrl+V",
  undo: MAC ? "⌘Z" : "Ctrl+Z",
  redo: MAC ? "⇧⌘Z" : "Ctrl+Shift+Z",
  upload: MAC ? "⌥C U" : "Alt+C U",
  help: "?",
} as const;

/** The display name of a folder: special folders are named by the product. */
export function folderLabel(
  kind: FolderKind | null | undefined,
  name: string,
): string {
  if (kind === "personal") return defineSourceText("My files");
  if (kind === "former_members") return defineSourceText("Former members");
  return name;
}

/** A path as the Library names it: an untruncated path starts at "Shared files". */
export function folderPathSegmentLabels(path: FolderPath): string[] {
  return path.segments.map((segment, index) =>
    index === 0 && !path.truncated && segment.kind === "folder"
      ? defineSourceText("Shared files")
      : folderLabel(segment.kind, segment.name),
  );
}

export function folderPathLabel(path: FolderPath): string {
  const names = folderPathSegmentLabels(path);
  return (path.truncated ? ["…", ...names] : names).join(" / ");
}
