import { useMemo, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { askTeammate, useTeammates } from "../loginRequests";
import type { ProjectConnectionsData } from "../useProjectConnections";
import { signInKind } from "./connectorCapabilities";
import { SignedInAs } from "./SignedInAs";

/**
 * Ask one teammate to put sources on their own login. They get a
 * notification and answer from Connections; each source keeps its setup.
 */
export function AskTeammateDialog({
  projectId,
  data,
  specs,
  initialSelected,
  onClose,
  onSent,
}: {
  projectId: string;
  data: ProjectConnectionsData;
  specs: Map<string, ConnectorTypeSpec>;
  /** Sources ticked when the dialog opens. */
  initialSelected: string[];
  onClose: () => void;
  onSent: (message: string) => void;
}) {
  const { data: teammates, error: teammatesError } = useTeammates(projectId);
  const [recipientId, setRecipientId] = useState("");
  const [selected, setSelected] = useState<Set<string>>(
    () => new Set(initialSelected),
  );
  const [busy, setBusy] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const error = sendError ?? teammatesError;

  const accounts = useMemo(
    () => new Map(data.accounts.map((account) => [account.id, account])),
    [data.accounts],
  );
  // Public sources have no sign-in to hand over.
  const sources = data.connections.filter((source) => {
    const spec = specs.get(source.connector_type);
    return spec !== undefined && signInKind(spec) !== "none";
  });
  const alreadyTheirs = (accountId: string | null) =>
    Boolean(recipientId) &&
    accountId !== null &&
    accounts.get(accountId)?.owner_user_id === recipientId;
  const chosen = sources.filter(
    (source) => selected.has(source.id) && !alreadyTheirs(source.account_id),
  );
  const recipient = teammates?.find((person) => person.id === recipientId);

  const toggle = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const send = async () => {
    if (!recipient || chosen.length === 0) return;
    setBusy(true);
    setSendError(null);
    try {
      await askTeammate(
        projectId,
        recipient.id,
        chosen.map((source) => source.id),
      );
      const person = recipient.name ?? recipient.email;
      onSent(
        chosen.length === 1
          ? defineSourceText("Asked {value0} to sign in for {value1}.", {
              value0: person,
              value1: chosen[0].display_name,
            })
          : defineSourceText("Asked {value0} to sign in for {value1} sources.", {
              value0: person,
              value1: chosen.length,
            }),
      );
      onClose();
    } catch (reason) {
      setSendError(
        extractErrorMessage(reason, defineSourceText("Could not send.")),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[90vh] max-w-lg flex-col">
        <DialogTitle>
          {defineSourceText("Ask a teammate to sign in")}
        </DialogTitle>
        <p className="text-sm text-muted-foreground">
          {defineSourceText(
            "They get a notification and choose one of their logins. Each source keeps what it syncs and the pipelines that use it.",
          )}
        </p>
        <label className="block space-y-1 text-sm">
          <span className="font-medium">{defineSourceText("Teammate")}</span>
          <select
            aria-label={defineSourceText("Teammate")}
            className="h-9 w-full min-w-0 rounded-md border border-input bg-background px-2"
            value={recipientId}
            disabled={teammates === null}
            onChange={(event) => setRecipientId(event.target.value)}
          >
            <option value="">
              {teammates === null && !teammatesError
                ? defineSourceText("Loading…")
                : defineSourceText("Choose a teammate")}
            </option>
            {teammates?.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name && person.name !== person.email
                  ? `${person.name} (${person.email})`
                  : person.email}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="min-h-0 space-y-1">
          <legend className="mb-1 text-sm font-medium">
            {defineSourceText("Sources")}
          </legend>
          {sources.length === 0 ? (
            <p className="rounded-lg border border-dashed p-3 text-sm">
              {defineSourceText("No source in this project uses a login.")}
            </p>
          ) : (
            <ul className="max-h-80 space-y-1 overflow-y-auto">
              {sources.map((source) => {
                const theirs = alreadyTheirs(source.account_id);
                const account = source.account_id
                  ? accounts.get(source.account_id)
                  : undefined;
                return (
                  <li key={source.id}>
                    <label
                      className={cn(
                        "flex min-w-0 items-center gap-3 rounded-lg border p-2.5 transition-colors duration-150 focus-within:ring-2 focus-within:ring-ring",
                        theirs
                          ? "border-border bg-surface-sunken opacity-60"
                          : selected.has(source.id)
                            ? "cursor-pointer selection-glass text-foreground"
                            : "cursor-pointer border-border bg-background hover:border-selection-border hover:bg-surface-hover",
                      )}
                    >
                      <input
                        type="checkbox"
                        className="size-4 shrink-0"
                        checked={selected.has(source.id) && !theirs}
                        disabled={theirs}
                        onChange={() => toggle(source.id)}
                      />
                      <ConnectorLogo
                        connectorType={source.connector_type}
                        size={20}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-body font-medium">
                          {source.display_name}
                        </span>
                        {theirs ? (
                          <span className="text-label text-muted-foreground">
                            {defineSourceText("Already uses their login")}
                          </span>
                        ) : account ? (
                          <SignedInAs
                            name={account.owner_name}
                            login={account.provider_login}
                            provider={specs.get(source.connector_type)?.display_name}
                            isYou={account.is_owner}
                          />
                        ) : (
                          <span className="text-label text-muted-foreground">
                            {defineSourceText("Uses a key saved on the source")}
                          </span>
                        )}
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </fieldset>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            {defineSourceText("Cancel")}
          </Button>
          <Button
            disabled={!recipient || chosen.length === 0 || busy}
            onClick={() => void send()}
          >
            {chosen.length > 1
              ? defineSourceText("Ask for {value0} sources", {
                  value0: chosen.length,
                })
              : defineSourceText("Ask")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
