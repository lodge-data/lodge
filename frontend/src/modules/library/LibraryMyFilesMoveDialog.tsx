import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import type { MovePreview } from "./api";
import type { MyFilesChoice } from "./confirmLibraryChange";

/** Confirms a move across the edge of My files, which changes who can see items. */
export function LibraryMyFilesMoveDialog({
  preview,
  onAnswer,
}: {
  preview: MovePreview;
  onAnswer: (choice: MyFilesChoice | null) => void;
}) {
  const { t: i18nT } = useI18n();
  const [keepSharing, setKeepSharing] = useState(false);
  const leaving = preview.leaving_my_files_count;
  const entering = preview.entering_my_files_count;
  const folder = preview.destination_name ?? i18nT("the destination folder");
  return (
    <Dialog open onOpenChange={(open) => !open && onAnswer(null)}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            {leaving
              ? i18nT("Move out of My files?")
              : i18nT("Move into My files?")}
          </DialogTitle>
          <DialogDescription className="space-y-2 text-meta">
            {leaving > 0 && (
              <span className="block">
                {keepSharing
                  ? leaving === 1
                    ? i18nT(
                        "1 item moves to {folder} and stays visible only to the people on its sharing list.",
                        { folder },
                      )
                    : i18nT(
                        "{count} items move to {folder} and stay visible only to the people on their sharing lists.",
                        { count: leaving, folder },
                      )
                  : leaving === 1
                    ? i18nT(
                        "1 item leaves My files and opens to everyone who can see {folder}.",
                        { folder },
                      )
                    : i18nT(
                        "{count} items leave My files and open to everyone who can see {folder}.",
                        { count: leaving, folder },
                      )}
              </span>
            )}
            {entering > 0 && (
              <span className="block">
                {entering === 1
                  ? i18nT(
                      "1 item moves into My files. Only you and the people on its sharing list will see it.",
                    )
                  : i18nT(
                      "{count} items move into My files. Only you and the people on their sharing lists will see them.",
                      { count: entering },
                    )}
              </span>
            )}
            {preview.message && (
              <span className="block">{preview.message}</span>
            )}
          </DialogDescription>
        </DialogHeader>
        {leaving > 0 && (
          <label className="flex items-center gap-2 text-meta">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={keepSharing}
              onChange={(event) => setKeepSharing(event.target.checked)}
            />
            {i18nT("Keep the current sharing list")}
          </label>
        )}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => onAnswer(null)}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            type="button"
            autoFocus
            onClick={() => onAnswer({ keepSharing })}
          >
            {i18nT("Move")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
