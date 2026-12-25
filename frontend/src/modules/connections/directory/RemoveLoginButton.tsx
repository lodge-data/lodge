import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { IconTrash } from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { IconAction } from "@/components/ui/icon-action";
import { defineSourceText } from "@/lib/i18n";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import { connectionHref } from "../connectionLinks";

/** One connection using a login, as `GET /connectors/accounts/{id}/uses` lists it. */
export interface LoginUse {
  id: string;
  name: string;
  project_id: string;
  project_name: string;
  pipelines: { id: string; name: string }[];
  can_remove: boolean;
}

interface LoginUses {
  connections: LoginUse[];
  /** Connections the caller can't see. Null when none are known, which does
   *  not mean none exist: the delete itself is the final check. */
  hidden: number | null;
}

type Load =
  | { kind: "loading" }
  | { kind: "failed"; message: string }
  | { kind: "ready"; uses: LoginUses };

const HIDDEN_USE = () =>
  defineSourceText(
    "A connection in a project you can't open also uses this login. Ask an organization admin to remove it.",
  );

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function refusalReason(error: unknown): string | undefined {
  if (!(error instanceof ApiRequestError)) return undefined;
  const detail = error.rawDetail;
  if (detail && typeof detail === "object" && "reason" in detail) {
    const reason = (detail as { reason?: unknown }).reason;
    return typeof reason === "string" ? reason : undefined;
  }
  return undefined;
}

function removeLabel(count: number): string {
  return count === 1
    ? defineSourceText("Remove 1 connection and the login")
    : defineSourceText("Remove {value0} connections and the login", {
        value0: count,
      });
}

function UseRow({
  use,
  account,
  onOpen,
}: {
  use: LoginUse;
  account: ConnectedAccount;
  onOpen: () => void;
}) {
  const blocked =
    !account.is_owner && account.owner_name
      ? defineSourceText("Only {value0} can remove this one", {
          value0: account.owner_name,
        })
      : defineSourceText("You can't remove this one");
  return (
    <li className="flex items-start justify-between gap-3 py-2">
      <div className="min-w-0 space-y-0.5 text-sm">
        <div className="break-words font-medium">{use.name}</div>
        <div className="break-words text-xs text-muted-foreground">
          {defineSourceText("In {value0}", { value0: use.project_name })}
        </div>
        <div className="break-words text-xs text-muted-foreground">
          {use.pipelines.length > 0
            ? defineSourceText("Synced by: {value0}", {
                value0: use.pipelines
                  .map((pipeline) => pipeline.name)
                  .join(", "),
              })
            : defineSourceText("No pipeline uses it")}
        </div>
        {!use.can_remove && (
          <div className="text-xs text-destructive">{blocked}</div>
        )}
      </div>
      <Button asChild size="sm" variant="outline" className="shrink-0">
        <Link to={connectionHref(use.project_id, use.id)} onClick={onOpen}>
          {defineSourceText("Open")}
        </Link>
      </Button>
    </li>
  );
}

/** Shows what deleting a login removes, then deletes it with its connections. */
function RemoveLoginDialog({
  account,
  provider,
  projectId,
  onClose,
  onRemoved,
}: {
  account: ConnectedAccount;
  provider: string;
  projectId: string;
  onClose: () => void;
  onRemoved: () => void;
}) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The delete found a connection no listing could show.
  const [hiddenRefused, setHiddenRefused] = useState(false);
  const query = `project_id=${encodeURIComponent(projectId)}`;
  const base = `/connectors/accounts/${encodeURIComponent(account.id)}`;

  const fetchUses = useCallback(() => {
    setLoad({ kind: "loading" });
    apiFetch<LoginUses>(`${base}/uses?${query}`)
      .then((uses) => setLoad({ kind: "ready", uses }))
      .catch((reason: unknown) =>
        setLoad({
          kind: "failed",
          message: errorMessage(
            reason,
            defineSourceText("Could not check where this login is used."),
          ),
        }),
      );
  }, [base, query]);
  useEffect(fetchUses, [fetchUses]);

  const connections = load.kind === "ready" ? load.uses.connections : [];
  const hiddenKnown = load.kind === "ready" && (load.uses.hidden ?? 0) > 0;
  const blocked = hiddenKnown || hiddenRefused;
  const anyNotRemovable = connections.some((use) => !use.can_remove);

  const remove = async () => {
    setBusy(true);
    setError(null);
    const withConnections =
      connections.length > 0 ? "&with_connections=true" : "";
    try {
      await apiFetch(`${base}/remove?${query}${withConnections}`, {
        method: "POST",
      });
      toast.success(defineSourceText("Login deleted"));
      onClose();
      onRemoved();
    } catch (reason) {
      if (refusalReason(reason) === "hidden_use") setHiddenRefused(true);
      else
        setError(
          errorMessage(
            reason,
            defineSourceText("Could not delete this login."),
          ),
        );
    } finally {
      setBusy(false);
    }
  };

  const inUse = connections.length > 0;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogTitle>
          {inUse
            ? defineSourceText("This login is still in use")
            : defineSourceText("Delete this {value0} login?", {
                value0: provider,
              })}
        </DialogTitle>
        <DialogDescription>
          {inUse
            ? defineSourceText(
                "Deleting the login removes these connections too. Pipelines that use them stop syncing from them. Data already brought in stays.",
              )
            : defineSourceText(
                "Lodge signs out of {value0} as {value1} and forgets this login.",
                { value0: provider, value1: account.display_name },
              )}
        </DialogDescription>
        {load.kind === "loading" && (
          <p role="status" className="text-sm text-muted-foreground">
            {defineSourceText("Checking where this login is used")}
          </p>
        )}
        {load.kind === "failed" && (
          <div role="alert" className="space-y-2 text-sm">
            <p>{load.message}</p>
            <Button size="sm" variant="outline" onClick={fetchUses}>
              {defineSourceText("Try again")}
            </Button>
          </div>
        )}
        {inUse && (
          <ul
            aria-label={defineSourceText("Connections using this login")}
            className="divide-y rounded-lg border px-3"
          >
            {connections.map((use) => (
              <UseRow
                key={use.id}
                use={use}
                account={account}
                onOpen={onClose}
              />
            ))}
          </ul>
        )}
        {blocked && (
          <p role="alert" className="text-sm text-destructive">
            {HIDDEN_USE()}
          </p>
        )}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {defineSourceText("Cancel")}
          </Button>
          {load.kind === "ready" && !blocked && (
            <Button
              variant="destructive"
              disabled={busy || anyNotRemovable}
              onClick={() => void remove()}
            >
              {inUse
                ? removeLabel(connections.length)
                : defineSourceText("Delete login")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The trash button on a login card. It opens a dialog that shows where the
 *  login is used before anything is deleted. */
export function RemoveLoginButton({
  account,
  provider,
  projectId,
  onRemoved,
}: {
  account: ConnectedAccount;
  provider: string;
  projectId: string;
  onRemoved: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <span className="absolute right-2 top-2">
      <IconAction
        label={defineSourceText("Delete the {value0} login {value1}", {
          value0: provider,
          value1: account.display_name,
        })}
        tooltip={defineSourceText("Delete login")}
        size="row"
        onClick={() => setOpen(true)}
      >
        <IconTrash className="size-4" aria-hidden />
      </IconAction>
      {open && (
        <RemoveLoginDialog
          account={account}
          provider={provider}
          projectId={projectId}
          onClose={() => setOpen(false)}
          onRemoved={onRemoved}
        />
      )}
    </span>
  );
}
