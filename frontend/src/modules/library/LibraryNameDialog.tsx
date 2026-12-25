import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";

export function LibraryNameDialog({
  title,
  initialName,
  maxLength = 1024,
  onSave,
  onClose,
}: {
  title: string;
  initialName: string;
  maxLength?: number;
  onSave: (name: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState(initialName);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setError("");
    try {
      await onSave(name.trim());
      onClose();
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="sr-only">
            {i18nT("Enter a name")}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={(event) => void submit(event)} className="space-y-3">
          <label className="block space-y-1 text-xs">
            {i18nT("Name")}
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              autoFocus
              onFocus={(event) => event.target.select()}
              required
              maxLength={maxLength}
              disabled={busy}
            />
          </label>
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={onClose}
            >
              {i18nT("Cancel")}
            </Button>
            <Button disabled={busy || !name.trim()}>
              {busy ? i18nT("Saving") : i18nT("Save")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
