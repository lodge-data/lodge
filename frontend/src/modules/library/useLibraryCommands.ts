import { useSyncExternalStore } from "react";
import { toast } from "sonner";
import { useI18n } from "@/lib/i18n";
import { libraryApi, type LibraryItem, type TransferJob } from "./api";
import type { LibraryCommand } from "./LibraryItemMenu";
import { supportsTransfer } from "./selection";
import type { useLibraryActions } from "./useLibraryActions";
import {
  readLibraryClipboard,
  writeLibraryClipboard,
  subscribeLibraryClipboard,
} from "./libraryClipboard";

export function useLibraryCommands({
  projectId,
  folderId,
  selected,
  canWrite,
  trash,
  actions,
  open,
  link,
  showDetails,
  openInfo,
  setTransfer,
}: {
  projectId: string;
  folderId: string;
  selected: LibraryItem[];
  canWrite: boolean;
  trash: boolean;
  actions: ReturnType<typeof useLibraryActions>;
  open: (item: LibraryItem, newTab?: boolean) => void;
  link: (item: LibraryItem) => string;
  showDetails: () => void;
  openInfo: (item: LibraryItem) => void;
  setTransfer: (job: TransferJob) => void;
}) {
  const { t: i18nT } = useI18n();
  const clipboard = useSyncExternalStore(
    subscribeLibraryClipboard,
    readLibraryClipboard,
    () => null,
  );
  const copy = (cut: boolean, items: LibraryItem[] = selected) => {
    if (!items.length || trash || (cut && !canWrite)) return;
    if (!cut && !supportsTransfer(items, "copy")) return;
    writeLibraryClipboard({ projectId, items, cut });
    actions.notify(cut ? i18nT("Ready to move") : i18nT("Ready to copy"));
  };
  const paste = (shortcut = false) => {
    const value = readLibraryClipboard();
    if (!value || value.projectId !== projectId || !canWrite || trash) return;
    void actions.run(async () => {
      if (shortcut) await actions.shortcut(value.items, folderId);
      else if (value.cut) {
        const moved = await actions.move(value.items, folderId);
        if (moved && readLibraryClipboard() === value)
          writeLibraryClipboard(null);
      } else
        setTransfer(
          await libraryApi.startTransfer(
            projectId,
            "copy",
            value.items.map((item) => ({ type: item.type, id: item.id })),
            folderId,
          ),
        );
    });
  };
  // Row actions (hover buttons, a row's menu) pass their own items; keyboard
  // and selection-bar commands act on the current selection.
  const command = (
    command: LibraryCommand,
    items: LibraryItem[] = selected,
  ) => {
    if (!items.length) return;
    const item = items[0];
    if (command === "details") return showDetails();
    if (command === "info" && items.length === 1) return openInfo(item);
    if (command === "share" && items.length === 1)
      return actions.setDialog({ kind: "share", item });
    if (!trash && command === "open")
      return items.forEach((item) => open(item));
    if (!trash && command === "open-tab")
      return items.forEach((item) => open(item, true));
    if (command === "copy-link" || command === "copy-name") {
      void navigator.clipboard
        .writeText(
          items
            .map(command === "copy-link" ? link : (item) => item.name)
            .join("\n"),
        )
        .then(
          () =>
            actions.notify(
              command === "copy-link"
                ? i18nT(items.length > 1 ? "Links copied" : "Link copied")
                : i18nT(items.length > 1 ? "Names copied" : "Name copied"),
            ),
          (error) => toast.error(String(error)),
        );
      return;
    }
    if (command === "download" && !trash && supportsTransfer(items, "download"))
      return void actions.run(async () =>
        setTransfer(
          await libraryApi.startTransfer(
            projectId,
            "download",
            items.map((item) => ({ type: item.type, id: item.id })),
          ),
        ),
      );
    if (command === "star" && !trash) return void actions.star(items);
    if (command === "copy-items") return copy(false, items);
    if (!canWrite) return;
    if (trash) {
      if (command === "restore") void actions.restore(items);
      if (command === "delete" || command === "trash")
        void actions.deleteForever(items);
      return;
    }
    if (command === "cut") return copy(true, items);
    if (command === "annotate" && items.length === 1 && item.asset)
      return actions.setDialog({ kind: "annotate", item });
    if (
      command === "rename" &&
      items.length === 1 &&
      item.type !== "published_dataset"
    )
      return actions.setDialog({ kind: "rename", item });
    if (command === "move" || command === "shortcut")
      return actions.setDialog({ kind: command, items });
    if (command === "trash") return void actions.trash(items);
    if (command === "copy" && supportsTransfer(items, "copy"))
      return void actions.run(async () =>
        setTransfer(
          await libraryApi.startTransfer(
            projectId,
            "copy",
            items.map((item) => ({ type: item.type, id: item.id })),
            folderId,
          ),
        ),
      );
  };
  return {
    command,
    copy,
    paste,
    canPaste: Boolean(clipboard?.projectId === projectId && canWrite && !trash),
  };
}
