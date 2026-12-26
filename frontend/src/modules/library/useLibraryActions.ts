import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n } from "@/lib/i18n";
import {
  libraryApi,
  resolveLibraryFolder,
  type ItemRef,
  type LibraryItem,
  type MovePosition,
  type MovePreview,
} from "./api";
import {
  confirmedLibraryChange,
  type MyFilesChoice,
} from "./confirmLibraryChange";

type Step = { label: string; apply: () => Promise<Step | null> };
export type LibraryDialog =
  | { kind: "rename" | "share" | "annotate"; item: LibraryItem }
  | { kind: "folder" }
  | { kind: "move" | "shortcut"; items: LibraryItem[] }
  | null;
const refs = (items: ItemRef[]): ItemRef[] =>
  items.map((item) => ({ type: item.type, id: item.id }));
export function useLibraryActions({
  projectId,
  folderId,
  refresh,
  clear,
}: {
  projectId: string;
  folderId: string;
  refresh: () => void;
  clear: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [dialog, setDialog] = useState<LibraryDialog>(null);
  const [crossing, setCrossing] = useState<{
    preview: MovePreview;
    answer: (choice: MyFilesChoice | null) => void;
  } | null>(null);
  const confirmMyFiles = (preview: MovePreview) =>
    new Promise<MyFilesChoice | null>((resolve) =>
      setCrossing({
        preview,
        answer: (choice) => {
          setCrossing(null);
          resolve(choice);
        },
      }),
    );
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [movingCount, setMovingCount] = useState(0);
  const trackMove = async <T>(count: number, apply: () => Promise<T>) => {
    setMovingCount(count);
    try {
      return await apply();
    } finally {
      setMovingCount(0);
    }
  };
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => setMessage(""), 4000);
    return () => clearTimeout(timer);
  }, [message]);
  // Confirms an action that has no undo step of its own (an undoable step
  // gets its toast, with Undo, from ``record``).
  const notify = (text: string) => {
    setMessage(text);
    toast(text);
  };
  const undoStack = useRef<Step[]>([]);
  const redoStack = useRef<Step[]>([]);
  const record = (step: Step) => {
    undoStack.current.push(step);
    redoStack.current = [];
    toast.success(step.label, {
      action: { label: i18nT("Undo"), onClick: () => void history(false) },
    });
  };
  const run = async (action: () => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      await action();
      refresh();
    } catch (error) {
      toast.error(String(error));
      setMessage(String(error));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };
  const history = async (redo: boolean) =>
    run(async () => {
      const source = redo ? redoStack.current : undoStack.current;
      const step = source.at(-1);
      if (!step) return;
      const reverse = await step.apply();
      if (reverse) {
        source.pop();
        (redo ? undoStack.current : redoStack.current).push(reverse);
        clear();
        notify(redo ? i18nT("Redone") : i18nT("Undone"));
      }
    });
  const relocate = (positions: MovePosition[]): Step => ({
    label: i18nT("Items moved"),
    apply: () =>
      trackMove(positions.length, async () => {
        const result = await confirmedLibraryChange(
          async (token, keepSharing) => {
            await libraryApi.undoMove(projectId, positions, token, keepSharing);
            return true;
          },
          confirm,
          confirmMyFiles,
        );
        return result
          ? relocate(
              positions.map((position) => ({
                ...position,
                expected_folder_id: position.restore_folder_id,
                restore_folder_id: position.expected_folder_id,
              })),
            )
          : null;
      }),
  });
  /** ``explainNoop`` says so when a chosen folder already holds every item. */
  const move = (
    items: LibraryItem[],
    destination: string,
    explainNoop = false,
  ) =>
    trackMove(items.length, async () => {
      destination = await resolveLibraryFolder(projectId, destination);
      const count = items.length;
      items = items.filter((item) => item.folder_id !== destination);
      setMovingCount(items.length);
      if (!items.length) {
        if (explainNoop)
          notify(
            count === 1
              ? i18nT("This item is already in that folder")
              : i18nT("These items are already in that folder"),
          );
        return false;
      }
      const result = await confirmedLibraryChange(
        (token, keepSharing) =>
          libraryApi.move(
            projectId,
            refs(items),
            destination,
            token,
            keepSharing,
          ),
        confirm,
        confirmMyFiles,
      );
      if (!result?.moved.length) return false;
      record(
        relocate(
          result.moved.map((item) => ({
            type: item.type,
            id: item.id,
            expected_folder_id: destination,
            restore_folder_id: item.from_folder_id,
          })),
        ),
      );
      clear();
      refresh();
      setMessage(i18nT("Items moved"));
      return true;
    });
  const renameStep = (
    item: LibraryItem,
    name: string | null,
    previous: string | null,
  ): Step => ({
    label: i18nT("Renamed"),
    apply: async () => {
      await renameValue(item, previous, name);
      return renameStep(item, previous, name);
    },
  });
  const renameValue = async (
    item: LibraryItem,
    name: string | null,
    expected?: string | null,
  ) => {
    if (item.type === "shortcut")
      return (
        await libraryApi.renameShortcut(projectId, item.id, name, expected)
      ).old_name;
    if (name === null) throw new Error(i18nT("Name is required"));
    if (item.type === "folder")
      return (
        await libraryApi.renameFolder(
          projectId,
          item.id,
          name,
          expected ?? undefined,
        )
      ).old_name;
    return (
      await libraryApi.renameAsset(
        item.type,
        item.id,
        name,
        expected ?? undefined,
      )
    ).old_name;
  };
  const rename = async (item: LibraryItem, name: string) => {
    const previous = await renameValue(
      item,
      name,
      item.type === "shortcut" ? undefined : item.name,
    );
    record(renameStep(item, name, previous));
    setMessage(i18nT("Renamed"));
    refresh();
  };
  const starStep = (items: LibraryItem[], starred: boolean): Step => ({
    label: starred ? i18nT("Starred") : i18nT("Unstarred"),
    apply: async () => {
      await libraryApi.star(projectId, refs(items), !starred);
      return starStep(items, !starred);
    },
  });
  const star = (items: LibraryItem[]) =>
    run(async () => {
      const starred = !items.every((item) => item.starred);
      const previous = items.filter((item) => item.starred !== starred);
      if (!previous.length) return;
      await libraryApi.star(projectId, refs(previous), starred);
      record(starStep(previous, starred));
      setMessage(starred ? i18nT("Starred") : i18nT("Unstarred"));
    });
  const trashAgain = (items: ItemRef[]): Step => ({
    label: i18nT("Moved to trash"),
    apply: async () => {
      const result = await libraryApi.trash(projectId, refs(items));
      return restoreStep(
        items,
        result.trashed.map((item) => item.trash_id),
      );
    },
  });
  const restoreStep = (items: ItemRef[], ids: string[]): Step => ({
    label: i18nT("Moved to trash"),
    apply: async () => {
      await libraryApi.restore(projectId, ids);
      return trashAgain(items);
    },
  });
  const trash = (items: LibraryItem[]) =>
    run(async () => {
      const result = await libraryApi.trash(projectId, refs(items));
      record(
        restoreStep(
          items,
          result.trashed.map((item) => item.trash_id),
        ),
      );
      clear();
      setMessage(i18nT("Moved to trash"));
    });
  const restore = (items: LibraryItem[], destination?: string) =>
    run(async () => {
      const ids = items.flatMap((item) =>
        item.trash_id ? [item.trash_id] : [],
      );
      if (destination)
        destination = await resolveLibraryFolder(projectId, destination);
      const result = await confirmedLibraryChange(
        (token, keepSharing) =>
          libraryApi.restore(projectId, ids, destination, token, keepSharing),
        confirm,
        confirmMyFiles,
      );
      if (!result) return;
      record(trashAgain(items));
      clear();
      setMessage(i18nT("Restored"));
    });
  const deleteForever = (items: LibraryItem[]) =>
    run(async () => {
      if (
        !(await confirm({
          title: i18nT("Delete forever?"),
          description: i18nT(
            "These items and their contents cannot be restored.",
          ),
          confirmLabel: i18nT("Delete forever"),
          variant: "destructive",
        }))
      )
        return;
      await libraryApi.deleteForever(
        projectId,
        items.flatMap((item) => (item.trash_id ? [item.trash_id] : [])),
      );
      clear();
      notify(i18nT("Deleted forever"));
    });
  const shortcut = async (items: LibraryItem[], destination: string) => {
    destination = await resolveLibraryFolder(projectId, destination);
    const made = [];
    try {
      for (const item of items)
        made.push(
          await libraryApi.createShortcut(
            projectId,
            destination,
            item.item_type === "shortcut" && item.shortcut
              ? { type: item.shortcut.type, id: item.shortcut.id }
              : { type: item.type, id: item.id },
          ),
        );
    } catch (error) {
      if (made.length)
        toast.error(
          i18nT("{count} shortcuts created before the request failed", {
            count: made.length,
          }),
        );
      throw error;
    }
    refresh();
    notify(i18nT("Shortcut added"));
  };
  const createFolder = async (name: string) => {
    const folder = await libraryApi.createFolder(
      projectId,
      folderId === "root" ? null : folderId,
      name,
    );
    record({
      label: i18nT("Folder created"),
      apply: async () => {
        const result = await libraryApi.trash(
          projectId,
          [{ type: "folder", id: folder.id }],
          true,
        );
        return restoreStep(
          [{ type: "folder", id: folder.id }],
          result.trashed.map((item) => item.trash_id),
        );
      },
    });
    refresh();
    setMessage(i18nT("Folder created"));
  };
  return {
    notify,
    dialog,
    setDialog,
    crossing,
    busy,
    movingCount,
    message,
    setMessage,
    run,
    move,
    rename,
    star,
    trash,
    restore,
    deleteForever,
    shortcut,
    createFolder,
    undo: () => history(false),
    redo: () => history(true),
  };
}
