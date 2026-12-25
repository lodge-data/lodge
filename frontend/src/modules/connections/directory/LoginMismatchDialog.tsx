import { useState } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { defineSourceText } from "@/lib/i18n";
import { connectionAccountHref } from "../connectionLinks";
import { authorizeHref, type LoginMismatch } from "./loginIdentity";

/**
 * Shown when a sign-in or a new key named a different provider account than
 * the login had. Lodge kept everything as it was. The person either tries
 * again as the expected account, or confirms the switch after seeing which
 * connections read through this login and could lose sight of their items.
 */
export function LoginMismatchDialog({
  mismatch,
  provider,
  projectId,
  connections,
  hidden = 0,
  onClose,
  onSwitched,
}: {
  mismatch: LoginMismatch;
  /** The provider's name, such as "Google Drive". */
  provider: string;
  projectId: string | null;
  /** Names of the connections that read through this login that the person
   *  can see, or null when Lodge could not list them. */
  connections: string[] | null;
  /** How many more read through it that the person cannot see. */
  hidden?: number;
  onClose: () => void;
  /** A held key was applied; reload what the page shows. */
  onSwitched: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { signedInAs, expected } = mismatch;
  // A held key is confirmed by whoever entered it, inside a project for a login.
  const canSwitch =
    mismatch.via === "sign-in" ||
    (mismatch.pendingId !== null && (mismatch.connectionId !== null || projectId !== null));

  const signInAgain = (extra: Record<string, string>) => {
    if (mismatch.via !== "sign-in" || !projectId) return;
    const back = connectionAccountHref(projectId, mismatch.accountId);
    window.location.assign(
      authorizeHref(mismatch.connectorType, {
        project_id: projectId,
        account_id: mismatch.accountId,
        next: back,
        ...(mismatch.retryFlag ? { [mismatch.retryFlag]: "true" } : {}),
        ...extra,
      }),
    );
  };

  const switchKey = async () => {
    if (mismatch.via !== "key" || !mismatch.pendingId) return;
    setBusy(true);
    setError(null);
    try {
      if (mismatch.accountId)
        await apiFetch(`/connectors/accounts/${mismatch.accountId}/switch-identity`, {
          method: "POST",
          body: JSON.stringify({ pending_id: mismatch.pendingId, project_id: projectId }),
        });
      else
        await apiFetch(`/connectors/${mismatch.connectionId}/switch-identity`, {
          method: "POST",
          body: JSON.stringify({ pending_id: mismatch.pendingId }),
        });
      onSwitched();
      onClose();
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : defineSourceText("Could not switch."),
      );
    } finally {
      setBusy(false);
    }
  };

  const confirmSwitch = () =>
    mismatch.via === "sign-in" ? signInAgain({ switch_to: signedInAs }) : void switchKey();

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogTitle className="pr-8 [overflow-wrap:anywhere]">
          {mismatch.via === "sign-in"
            ? defineSourceText("You signed into {value0} as {value1}, but this connection uses {value2}", {
                value0: provider,
                value1: signedInAs,
                value2: expected,
              })
            : defineSourceText("This {value0} key is for {value1}, but this connection uses {value2}", {
                value0: provider,
                value1: signedInAs,
                value2: expected,
              })}
        </DialogTitle>
        <p className="text-sm">{defineSourceText("Lodge did not change anything.")}</p>
        {confirming ? (
          <div
            role="alert"
            className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm [overflow-wrap:anywhere]"
          >
            <p className="font-medium">
              {defineSourceText(
                "After the switch, this {value0} login reads as {value1}. Anything shared only with {value2} stops syncing.",
                { value0: provider, value1: signedInAs, value2: expected },
              )}
            </p>
            {connections === null ? (
              <p>
                {defineSourceText(
                  "Lodge could not list the connections that read through this login.",
                )}
              </p>
            ) : connections.length > 0 ? (
              <>
                <p>{defineSourceText("These connections read through this login:")}</p>
                <ul className="max-h-40 list-disc overflow-y-auto pl-5">
                  {connections.map((name) => (
                    <li key={name}>{name}</li>
                  ))}
                </ul>
              </>
            ) : (
              hidden === 0 && (
                <p>{defineSourceText("No connection reads through this login yet.")}</p>
              )
            )}
            {hidden > 0 && (
              <p>
                {hidden === 1
                  ? defineSourceText("1 more connection you can't see reads through it too.")
                  : defineSourceText(
                      "{value0} more connections you can't see read through it too.",
                      { value0: hidden },
                    )}
              </p>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]">
            {defineSourceText(
              "Everything it syncs was shared with {value0}. Signing in as another account can hide those items from Lodge.",
              { value0: expected },
            )}
          </p>
        )}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          {confirming ? (
            <>
              <Button variant="ghost" onClick={() => setConfirming(false)}>
                {defineSourceText("Back")}
              </Button>
              <Button
                variant="destructive"
                className="h-auto max-w-full whitespace-normal py-2 text-left [overflow-wrap:anywhere]"
                disabled={busy}
                onClick={confirmSwitch}
              >
                {defineSourceText("Switch to {value0}", { value0: signedInAs })}
              </Button>
            </>
          ) : (
            <>
              {canSwitch && (
                <Button
                  variant="outline"
                  className="h-auto max-w-full whitespace-normal py-2 text-left [overflow-wrap:anywhere]"
                  onClick={() => setConfirming(true)}
                >
                  {defineSourceText("Switch {value0} account to {value1}", {
                    value0: provider,
                    value1: signedInAs,
                  })}
                </Button>
              )}
              {mismatch.via === "sign-in" ? (
                <Button
                  className="h-auto max-w-full whitespace-normal py-2 text-left [overflow-wrap:anywhere]"
                  onClick={() => signInAgain({})}
                >
                  {defineSourceText("Try again as {value0}", { value0: expected })}
                </Button>
              ) : (
                <Button
                  className="h-auto max-w-full whitespace-normal py-2 text-left [overflow-wrap:anywhere]"
                  onClick={onClose}
                >
                  {defineSourceText("Enter the key for {value0}", { value0: expected })}
                </Button>
              )}
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
