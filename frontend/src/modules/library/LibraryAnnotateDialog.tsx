import { useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import { AssetAnnotationEditor } from "@/modules/workspace/AssetAnnotations";
import type { AssetDescriptor } from "@/modules/workspace/api";
import type { LibraryItem } from "./api";

/** Add or remove an item's tags and edit its note without leaving the list. */
export function LibraryAnnotateDialog({
  projectId,
  item,
  asset,
  onSaved,
  onClose,
}: {
  projectId: string;
  item: LibraryItem;
  asset: AssetDescriptor;
  onSaved: () => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  // The listing reloads after each save; this copy keeps the chips current
  // while the dialog stays open on the item it was opened for.
  const [tags, setTags] = useState(asset.tags);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="break-words pr-8">
            {i18nT("Tags and note for {value0}", { value0: item.name })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Tags show in the Library and the Data Map. Hover an item's note icon to read its note.",
            )}
          </DialogDescription>
        </DialogHeader>
        <AssetAnnotationEditor
          projectId={projectId}
          kind={asset.kind}
          assetId={asset.id}
          tags={tags}
          onChanged={(patch) => {
            if (patch.tags) setTags(patch.tags);
            onSaved();
          }}
        />
      </DialogContent>
    </Dialog>
  );
}
