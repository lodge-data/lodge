import { useEditorSession } from "@/hooks/useEditorSession";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  renameWorkspaceByKind,
  type WorkspaceArtifact,
} from "./api";
import { useI18n } from "@/lib/i18n";

interface RenameWorkspaceDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  artifact: WorkspaceArtifact | null;
  onRenamed: () => void;
}

export function RenameWorkspaceDialog({
  open,
  onOpenChange,
  artifact,
  onRenamed,
}: RenameWorkspaceDialogProps) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEditorSession(open, JSON.stringify([artifact?.kind, artifact?.id]), () => {
    if (open && artifact) setName(artifact.name);
  });

  if (!artifact) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      toast.error(i18nT("Name is required"));
      return;
    }
    if (trimmed === artifact.name) {
      onOpenChange(false);
      return;
    }
    setSubmitting(true);
    try {
      await renameWorkspaceByKind(artifact.kind, artifact.id, trimmed);
      onRenamed();
      onOpenChange(false);
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to rename"),
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>{i18nT("Rename workspace")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Updates the workspace label everywhere it appears. The new name takes effect immediately.",
              )}
            </DialogDescription>
          </DialogHeader>
          <div className="mt-4 flex flex-col gap-1.5">
            <label
              htmlFor="rename-workspace-name"
              className="text-xs font-medium text-foreground"
            >
              {i18nT("Name")}
            </label>
            <Input
              id="rename-workspace-name"
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={256}
              required
            />
          </div>
          <DialogFooter className="mt-6">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              {i18nT("Cancel")}
            </Button>
            <Button type="submit" size="sm" disabled={submitting}>
              {submitting ? i18nT("Saving…") : i18nT("Save")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
