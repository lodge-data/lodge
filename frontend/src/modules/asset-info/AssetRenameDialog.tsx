import { useEditorSession } from "@/hooks/useEditorSession";
import { type FormEvent, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { AssetKind } from "@/modules/workspace/api";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { renameAsset } from "./api";
import { useI18n } from "@/lib/i18n";

interface AssetRenameDialogProps {
  kind: AssetKind;
  assetId: string;
  currentName: string;
  onRenamed?: (name: string) => void | Promise<void>;
  onClose: () => void;
}

export function AssetRenameDialog({
  kind,
  assetId,
  currentName,
  onRenamed,
  onClose,
}: AssetRenameDialogProps) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState(currentName);
  const [submitting, setSubmitting] = useState(false);

  useEditorSession(true, JSON.stringify([kind, assetId]), () => {
    setName(currentName);
  });

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      showErrorToast("Name is required");
      return;
    }
    if (trimmed === currentName) {
      onClose();
      return;
    }
    setSubmitting(true);
    try {
      const renamed = await renameAsset(kind, assetId, trimmed);
      await onRenamed?.(renamed.name);
      showSuccessToast("Renamed");
      onClose();
    } catch (err) {
      showErrorToast(err instanceof Error ? err.message : "Failed to rename");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <DialogContent>
      <form onSubmit={handleSubmit}>
        <DialogHeader>
          <DialogTitle>{i18nT("Rename asset")}</DialogTitle>
          <DialogDescription>
            {i18nT("Enter a new name for this asset.")}
          </DialogDescription>
        </DialogHeader>
        <div className="mt-4 flex flex-col gap-1.5">
          <label
            htmlFor="asset-rename-name"
            className="text-foreground text-xs font-medium"
          >
            {i18nT("Name")}
          </label>
          <Input
            id="asset-rename-name"
            autoFocus
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={1024}
            required
          />
        </div>
        <DialogFooter className="mt-6">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onClose}
            disabled={submitting}
          >
            {i18nT("Cancel")}
          </Button>
          <Button type="submit" size="sm" disabled={submitting}>
            {submitting ? i18nT("Renaming...") : i18nT("Rename")}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}
