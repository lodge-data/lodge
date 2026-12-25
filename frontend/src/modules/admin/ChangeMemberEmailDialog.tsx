import { type FormEvent, useEffect, useState } from "react";
import { toast } from "sonner";
import { extractErrorMessage } from "@/api/response";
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
import { startMemberEmailChange } from "@/modules/account/emailChangeApi";
import type { User } from "./userManagementTypes";

/**
 * An administrator names a member's new login email. Lodge emails a link to
 * that address and the member's email changes only when someone opens it, so
 * the dialog never claims the change is done.
 */
export function ChangeMemberEmailDialog({
  user,
  onClose,
}: {
  user: Pick<User, "id" | "email"> | null;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [newEmail, setNewEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setNewEmail("");
    setError(null);
  }, [user?.id]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!user) return;
    setBusy(true);
    setError(null);
    try {
      const started = await startMemberEmailChange(user.id, newEmail.trim());
      toast.success(
        i18nT(
          "Link sent to {value0}. {value1} keeps signing in with the current email until it is opened.",
          { value0: started.new_email, value1: user.email },
        ),
      );
      onClose();
    } catch (cause) {
      setError(
        extractErrorMessage(cause, i18nT("Could not start the email change.")),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={user !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{i18nT("Change login email")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Lodge emails a confirmation link to the new address. The login email for {value0} changes when that link is opened, and every device is signed out.",
              { value0: user?.email ?? "" },
            )}
          </DialogDescription>
        </DialogHeader>
        <form id="change-member-email-form" onSubmit={submit} noValidate>
          <Input
            type="email"
            aria-label={i18nT("New login email")}
            placeholder={i18nT("New login email")}
            value={newEmail}
            onChange={(event) => setNewEmail(event.target.value)}
            autoComplete="off"
            autoFocus
            disabled={busy}
          />
          {error && (
            <p className="mt-2 text-xs text-destructive" role="alert">
              {error}
            </p>
          )}
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {i18nT("Cancel")}
          </Button>
          <Button
            type="submit"
            form="change-member-email-form"
            disabled={busy || !newEmail.trim()}
          >
            {busy ? i18nT("Sending...") : i18nT("Send link")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
