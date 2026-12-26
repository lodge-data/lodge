import { useEffect, useRef, type DragEvent } from "react";
import { toast } from "sonner";
import { useI18n } from "@/lib/i18n";
import { libraryApi, type LibraryItem, type TransferJob } from "./api";
import { itemKey } from "./selection";
import { planDrop, type UploadPlan } from "./directoryUpload";
import type { useLibraryActions } from "./useLibraryActions";
export interface LibraryUpload {
  id: number;
  folder: string;
  plan: UploadPlan;
}
const DRAG_TYPE = "application/x-lodge-library-items";
export function useLibraryDrag({
  projectId,
  folderId,
  canWrite,
  trash,
  selected,
  selection,
  setSelected,
  setFocused,
  actions,
  setTransfer,
  upload,
  setUpload,
}: {
  projectId: string;
  folderId: string;
  canWrite: boolean;
  trash: boolean;
  selected: Set<string>;
  selection: LibraryItem[];
  setSelected: (keys: Set<string>) => void;
  setFocused: (key: string) => void;
  actions: ReturnType<typeof useLibraryActions>;
  setTransfer: (job: TransferJob) => void;
  upload: LibraryUpload | null;
  setUpload: (upload: LibraryUpload) => void;
}) {
  const { t: i18nT } = useI18n();
  const planning = useRef<AbortController | null>(null);
  useEffect(() => () => planning.current?.abort(), []);
  const dragStart = (event: DragEvent, item: LibraryItem) => {
    if (!canWrite) {
      event.preventDefault();
      return;
    }
    const chosen = selected.has(itemKey(item)) ? selection : [item];
    if (!selected.has(itemKey(item))) {
      setSelected(new Set([itemKey(item)]));
      setFocused(itemKey(item));
    }
    event.dataTransfer.setData(
      DRAG_TYPE,
      JSON.stringify({ projectId, items: chosen }),
    );
    event.dataTransfer.effectAllowed = "copyMove";
    const badge = document.createElement("div");
    badge.textContent =
      chosen.length === 1
        ? chosen[0].name
        : i18nT("{count} items", { count: chosen.length });
    badge.className =
      "fixed left-0 top-0 rounded bg-primary px-3 py-2 text-xs text-primary-foreground";
    document.body.appendChild(badge);
    event.dataTransfer.setDragImage(badge, 12, 12);
    requestAnimationFrame(() => badge.remove());
  };
  const drop = (event: DragEvent, requestedDestination?: string) => {
    event.preventDefault();
    event.stopPropagation();
    if (!canWrite || (trash && !requestedDestination)) return;
    const destination = requestedDestination ?? folderId;
    const encoded = event.dataTransfer.getData(DRAG_TYPE);
    if (encoded) {
      try {
        const payload = JSON.parse(encoded) as {
          projectId: string;
          items: LibraryItem[];
        };
        if (
          payload.projectId !== projectId ||
          !Array.isArray(payload.items) ||
          !payload.items.length
        )
          throw new Error(i18nT("Move items within the same project"));
        if (payload.items.every((item) => item.trash_id)) {
          void actions.restore(payload.items, destination);
          return;
        }
        const copy = event.altKey || event.ctrlKey;
        void actions.run(async () => {
          if (copy)
            setTransfer(
              await libraryApi.startTransfer(
                projectId,
                "copy",
                payload.items.map((item) => ({ type: item.type, id: item.id })),
                destination,
              ),
            );
          else
            await actions.move(
              payload.items,
              destination,
              Boolean(requestedDestination),
            );
        });
      } catch (error) {
        toast.error(String(error));
      }
      return;
    }
    if (upload || planning.current) {
      toast.error(i18nT("Finish or cancel the current upload first"));
      return;
    }
    const abort = new AbortController();
    planning.current = abort;
    void planDrop(
      event.dataTransfer.items,
      Array.from(event.dataTransfer.files),
      abort.signal,
    )
      .then(
        (plan) => {
          if (!abort.signal.aborted)
            setUpload({ id: Date.now(), folder: destination, plan });
        },
        (error) => {
          if (!abort.signal.aborted) toast.error(String(error));
        },
      )
      .finally(() => {
        if (planning.current === abort) planning.current = null;
      });
  };
  return { dragStart, drop };
}
