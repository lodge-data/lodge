import { useState, type FormEvent } from "react";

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
import { useI18n } from "@/lib/i18n";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";

import type { NewItemNaming } from "./projectWorkspaceCreateActions";

const MAX_NAME_LENGTH = 256;

/**
 * The one name prompt every "New ..." action opens before it creates
 * anything. The default name arrives selected, so Enter accepts it,
 * typing replaces it, and Escape cancels without creating an item. The
 * Location row shows where the item will land and lets the person change it.
 */
export function NameNewItemDialog({
  projectId,
  defaultFolderId,
  naming,
  onCancel,
  onCreate,
}: {
  projectId: string;
  /** The folder being browsed; the project root when absent. */
  defaultFolderId?: string;
  naming: NewItemNaming;
  onCancel: () => void;
  /** Creates the item. A rejection keeps the dialog open with the error. */
  onCreate: (name: string, folderId: string) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const destination = useCreateDestination(projectId, defaultFolderId);
  const [name, setName] = useState(() => i18nT(naming.defaultName));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const trimmed = name.trim();

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const folder = destination.folder;
    if (!trimmed || submitting || !folder) return;
    setSubmitting(true);
    setError(null);
    try {
      await onCreate(trimmed, folder.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : i18nT("Could not create it."));
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !submitting) onCancel();
      }}
    >
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(event) => void handleSubmit(event)}>
          <DialogHeader>
            <DialogTitle>{i18nT(naming.title)}</DialogTitle>
            <DialogDescription>
              {i18nT("Name it now. You can rename it later.")}
            </DialogDescription>
          </DialogHeader>
          <div className="mt-4 flex flex-col gap-1.5">
            <label
              htmlFor="name-new-item"
              className="text-xs font-medium text-foreground"
            >
              {i18nT("Name")}
            </label>
            <Input
              id="name-new-item"
              autoFocus
              onFocus={(event) => event.currentTarget.select()}
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={MAX_NAME_LENGTH}
              disabled={submitting}
              aria-invalid={error ? true : undefined}
            />
            {error ? (
              <p role="alert" className="text-xs text-destructive">
                {error}
              </p>
            ) : null}
          </div>
          <div className="mt-4">
            <CreateDestinationField
              projectId={projectId}
              destination={destination}
              disabled={submitting}
            />
          </div>
          <DialogFooter className="mt-6">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={onCancel}
              disabled={submitting}
            >
              {i18nT("Cancel")}
            </Button>
            <Button
              type="submit"
              size="sm"
              disabled={submitting || !trimmed || !destination.folder}
            >
              {submitting ? i18nT("Creating…") : i18nT("Create")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
