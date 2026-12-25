import { useEffect, useRef, useState } from "react";
import { IconX } from "@tabler/icons-react";
import { toast } from "sonner";

import { extractErrorMessage } from "@/api/response";
import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { connectOAuthAccount } from "@/modules/admin/connectors/connectorSetup/connectOAuthAccount";
import {
  answerWithLogin,
  cancelRequest,
  declineRequest,
  type LoginRequest,
  type LoginRequests,
  loginsForAll,
} from "../loginRequests";
import { reducedAccessLost } from "./reducedAccess";
import { changeCapabilities, signInKind } from "./connectorCapabilities";

/**
 * Open sign-in requests in this project: the ones asking the viewer to put
 * sources on their login, with the logins they can answer with, and (for
 * people who can change sources) the ones still waiting on someone else.
 */
export function LoginRequestsPanel({
  requests,
  specs,
  projectId,
  oauthNext,
  onAnswered,
  onConnectType,
}: {
  requests: LoginRequests;
  specs: Map<string, ConnectorTypeSpec>;
  projectId: string;
  oauthNext: string;
  /** A request was answered or withdrawn. ``movedSources`` when a source may
   *  now use another login, so connections need reloading too. */
  onAnswered: (movedSources: boolean) => void;
  /** Open a connector's page to add a login that is not a provider sign-in. */
  onConnectType: (connectorType: string) => void;
}) {
  const groups = new Map<string, LoginRequest[]>();
  for (const item of requests.incoming) {
    const key = `${item.requested_by.id}:${item.connector_type}`;
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  if (groups.size === 0 && requests.outgoing.length === 0) return null;
  return (
    <section
      aria-label={defineSourceText("Sign-in requests")}
      className="space-y-3"
    >
      {[...groups.entries()].map(([key, items]) => (
        <IncomingRequest
          key={key}
          items={items}
          spec={specs.get(items[0].connector_type)}
          projectId={projectId}
          oauthNext={oauthNext}
          onAnswered={onAnswered}
          onConnectType={onConnectType}
        />
      ))}
      {requests.outgoing.length > 0 && (
        <div className="rounded-xl border p-3">
          <h2 className="mb-2 text-sm font-semibold">
            {defineSourceText("Waiting for a teammate to sign in")}
          </h2>
          <ul className="max-h-60 space-y-1 overflow-y-auto">
            {requests.outgoing.map((item) => (
              <OutgoingRequest
                key={item.id}
                item={item}
                provider={
                  specs.get(item.connector_type)?.display_name ??
                  item.connector_type
                }
                onWithdrawn={() => onAnswered(false)}
              />
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

const CONNECTED_AT: Intl.DateTimeFormatOptions = {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
};

function IncomingRequest({
  items,
  spec,
  projectId,
  oauthNext,
  onAnswered,
  onConnectType,
}: {
  items: LoginRequest[];
  spec: ConnectorTypeSpec | undefined;
  projectId: string;
  oauthNext: string;
  onAnswered: (movedSources: boolean) => void;
  onConnectType: (connectorType: string) => void;
}) {
  const connectorType = items[0].connector_type;
  const provider = spec?.display_name ?? connectorType;
  const asker = items[0].requested_by.name ?? defineSourceText("A teammate");
  // Only logins the server checked will work for every source here.
  const offered = loginsForAll(items);
  // With no login that fits, signing in is the one thing to do.
  const signInFirst = offered.length === 0;
  const { formatDateTime } = useI18n();
  const oauth = spec !== undefined && signInKind(spec) === "oauth";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  // Requests already answered here, skipped if the list has not reloaded yet.
  const answered = useRef(new Set<string>());
  useEffect(() => () => controller.current?.abort(), []);

  const answer = async (accountId: string) => {
    setBusy(true);
    setError(null);
    try {
      for (const item of items) {
        if (answered.current.has(item.id)) continue;
        try {
          await answerWithLogin(item.id, accountId);
          answered.current.add(item.id);
        } catch (reason) {
          setError(
            defineSourceText("{value0}: {value1}", {
              value0: item.connector_name,
              value1: reducedAccessLost(reason)
                ? defineSourceText(
                    "This login can no longer do everything this source needs. Sign in again.",
                  )
                : extractErrorMessage(
                    reason,
                    defineSourceText("Could not switch."),
                  ),
            }),
          );
          return;
        }
      }
      toast.success(
        items.length === 1
          ? defineSourceText("{value0} now uses your login.", {
              value0: items[0].connector_name,
            })
          : defineSourceText("{value0} sources now use your login.", {
              value0: items.length,
            }),
      );
    } finally {
      setBusy(false);
      // Sources already switched stay switched; show what is left.
      onAnswered(true);
    }
  };

  // What a new login is created with: everything these sources use now.
  const needs = items.map((item) => item.needs);
  const grantedActions = [
    ...new Set(needs.flatMap((need) => need?.allowed_actions ?? ["read"])),
  ];
  const grantedBackground = needs.some((need) => need?.background);
  const grantedChanges = spec
    ? changeCapabilities(spec, grantedActions).map((item) => item.label)
    : [];

  const signIn = async () => {
    setError(null);
    const current = new AbortController();
    controller.current = current;
    setBusy(true);
    let accountId: string;
    try {
      accountId = await connectOAuthAccount(
        connectorType,
        {
          project_id: projectId,
          config: {},
          next: oauthNext,
          access: {
            audience: "projects",
            project_ids: [projectId],
            allowed_actions: grantedActions,
            background_enabled: grantedBackground,
          },
        },
        current.signal,
      );
    } catch (reason) {
      if (!current.signal.aborted)
        setError(
          extractErrorMessage(
            reason,
            defineSourceText("Sign-in failed. Try again."),
          ),
        );
      setBusy(false);
      return;
    }
    await answer(accountId);
  };

  const decline = async () => {
    setBusy(true);
    setError(null);
    try {
      for (const item of items) {
        if (answered.current.has(item.id)) continue;
        await declineRequest(item.id);
        answered.current.add(item.id);
      }
    } catch (reason) {
      setError(
        extractErrorMessage(reason, defineSourceText("Could not decline.")),
      );
    } finally {
      setBusy(false);
      onAnswered(false);
    }
  };

  return (
    <article className="space-y-3 rounded-xl border selection-glass p-4">
      <header className="flex min-w-0 items-start gap-3">
        <span className="grid size-9 shrink-0 place-items-center rounded-lg border bg-background">
          <ConnectorLogo connectorType={connectorType} size={20} />
        </span>
        <div className="min-w-0">
          <p className="text-sm font-semibold">
            {defineSourceText("{value0} asked you to sign in to {value1}", {
              value0: asker,
              value1: provider,
            })}
          </p>
          <p className="break-words text-sm text-muted-foreground">
            {defineSourceText("For {value0}. Each keeps what it syncs.", {
              value0: items.map((item) => item.connector_name).join(", "),
            })}
          </p>
        </div>
      </header>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {oauth && signInFirst && (
        <p className="text-xs text-muted-foreground">
          {grantedChanges.length > 0
            ? defineSourceText(
                "Signing in shares a new login with this project. Lodge can read through it and also: {value0}.",
                { value0: grantedChanges.join(", ") },
              )
            : defineSourceText(
                "Signing in shares a new login with this project. Lodge can only read through it.",
              )}
          {grantedBackground &&
            ` ${defineSourceText("Scheduled pipelines can use it while you are away.")}`}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {offered.map((login, index) => (
          <Button
            key={login.id}
            size="sm"
            variant={index === 0 ? "default" : "outline"}
            disabled={busy}
            onClick={() => void answer(login.id)}
          >
            {offered.length === 1
              ? defineSourceText("Use your {value0} login", {
                  value0: provider,
                })
              : defineSourceText("Use your login from {value0}", {
                  value0: formatDateTime(login.created_at, CONNECTED_AT),
                })}
          </Button>
        ))}
        {oauth ? (
          <Button
            size="sm"
            variant={signInFirst ? "default" : "outline"}
            disabled={busy}
            onClick={() => void signIn()}
          >
            {signInFirst
              ? defineSourceText("Sign in with {value0}", { value0: provider })
              : defineSourceText("Sign in with another account")}
          </Button>
        ) : (
          <Button
            size="sm"
            variant={signInFirst ? "default" : "outline"}
            disabled={busy}
            onClick={() => onConnectType(connectorType)}
          >
            {defineSourceText("Add your {value0} login", { value0: provider })}
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={() => void decline()}
        >
          {defineSourceText("Decline")}
        </Button>
      </div>
    </article>
  );
}

function OutgoingRequest({
  item,
  provider,
  onWithdrawn,
}: {
  item: LoginRequest;
  provider: string;
  onWithdrawn: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const withdraw = async () => {
    setBusy(true);
    setError(null);
    try {
      await cancelRequest(item.id);
      onWithdrawn();
    } catch (reason) {
      setError(
        extractErrorMessage(reason, defineSourceText("Could not withdraw.")),
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="flex min-w-0 items-center gap-2 text-sm">
      <ConnectorLogo connectorType={item.connector_type} size={16} />
      <span className="min-w-0 flex-1 truncate">
        {defineSourceText("{value0} ({value1}): waiting for {value2}", {
          value0: item.connector_name,
          value1: provider,
          value2: item.recipient.name ?? defineSourceText("a teammate"),
        })}
      </span>
      {error && (
        <span role="alert" className="text-xs text-destructive">
          {error}
        </span>
      )}
      <IconAction
        label={defineSourceText("Withdraw the request for {value0}", {
          value0: item.connector_name,
        })}
        disabled={busy}
        onClick={() => void withdraw()}
      >
        <IconX className="size-4" />
      </IconAction>
    </li>
  );
}
