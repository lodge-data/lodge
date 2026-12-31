import { useState } from "react";
import { IconArrowLeft, IconPlus } from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";
import { Pill } from "@/components/ui/pill";
import { defineSourceText } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { RESOURCE_PICKERS } from "@/modules/admin/connectors/connectorSetup/resourcePickers";
import type {
  ConnectedAccount,
  ConnectionAccess,
} from "@/modules/admin/connectors/connectorSetup/types";
import { useConfirm } from "@/providers/ConfirmProvider";
import type {
  ProjectConnection,
  ProjectConnectionsData,
} from "../useProjectConnections";
import { connectionAccountHref } from "../connectionLinks";
import { goToSignIn, signInAgainUrl } from "../signInAgain";
import type { ConnectionSync } from "../useConnectionSyncs";
import { loginProblem } from "./loginProblem";
import { LoginProblemBanner, SignInAgainButton } from "./SignInAgain";
import { AudiencePicker } from "./AudiencePicker";
import { CapabilityPanel } from "./CapabilityPanel";
import { hasChangeableSettings } from "./changeSource";
import { ChangeSourceDialog } from "./ChangeSourceDialog";
import { LoginReach } from "./LoginReach";
import { ScopeBadge } from "./connectionScope";
import { scopeSummary } from "./scopeSummary";
import { changeCapabilities, connectorProfile } from "./connectorCapabilities";
import { SignedInAs } from "./SignedInAs";
import { SourceRow } from "./SourceRow";

const READ_ONLY = ["read"];
const SHEETS_UPDATE = "google_drive.Row.update";
const DIRECTORY_UPDATE = "google_directory.User.update";
const GMAIL_SEND = "gmail.send";

/** Changes that need a new Google sign-in: the authorize flag that asks for each. */
const RECONNECT_ACTIONS: Record<string, { action: string; flag: string }> = {
  google_drive: { action: SHEETS_UPDATE, flag: "enable_sheets_update" },
  google_directory: {
    action: DIRECTORY_UPDATE,
    flag: "enable_directory_update",
  },
  gmail: { action: GMAIL_SEND, flag: "enable_gmail_send" },
};

function accessOf(account: ConnectedAccount): ConnectionAccess {
  return {
    audience: account.audience,
    project_ids: account.project_ids,
    allowed_actions: account.allowed_actions,
    background_enabled: account.background_enabled,
  };
}

/**
 * A connected login: whose it is and who can use it first, then what it can
 * do, then everything it feeds in this project.
 */
export function AccountDetailView({
  account,
  spec,
  data,
  projectId,
  projects,
  projectNames,
  requestedAction,
  syncs,
  onBack,
  onChanged,
  onBringIn,
  onOpenSource,
}: {
  account: ConnectedAccount;
  spec: ConnectorTypeSpec | undefined;
  data: ProjectConnectionsData;
  projectId: string;
  projects: { id: string; name: string }[];
  projectNames: Map<string, string>;
  /** A write action another page asked for, such as source write-back's
   * Sheets edit permission: ticked for the owner, who still saves it. */
  requestedAction?: string;
  /** Syncs started from this page, by connection id. */
  syncs: Record<string, ConnectionSync>;
  onBack: () => void;
  onChanged: () => void;
  onBringIn: () => void;
  onOpenSource: (source: ProjectConnection) => void;
}) {
  const confirm = useConfirm();
  const [saved, setSaved] = useState<ConnectionAccess>(() => accessOf(account));
  const [draft, setDraft] = useState<ConnectionAccess>(() =>
    requestedAction &&
    account.is_owner &&
    (data.supportedActions[account.connector_type] ?? []).includes(
      requestedAction,
    ) &&
    !saved.allowed_actions.includes(requestedAction)
      ? {
          ...saved,
          allowed_actions: [...saved.allowed_actions, requestedAction],
        }
      : saved,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("connection_account") !== account.id) return null;
    if (
      params.get("sheets_consent") === "declined" &&
      !account.allowed_actions.includes(SHEETS_UPDATE)
    ) {
      return defineSourceText(
        "Row editing is still off. Allow both Drive reading and Sheets editing in Google to turn it on.",
      );
    }
    if (
      params.get("directory_consent") === "declined" &&
      !account.allowed_actions.includes(DIRECTORY_UPDATE)
    ) {
      return defineSourceText(
        "Staff editing is still off. Sign in as a Google Workspace administrator and allow Lodge to manage user accounts to turn it on.",
      );
    }
    return null;
  });
  const provider = spec?.display_name ?? account.connector_type;
  const profile = spec ? connectorProfile(spec) : null;
  const changes = spec
    ? changeCapabilities(
        spec,
        data.supportedActions[spec.connector_type] ?? READ_ONLY,
      )
    : [];
  const sources = data.connections.filter(
    (item) => item.account_id === account.id,
  );
  // What it feeds here is changed from the top of this page. When that is more
  // than one connection, the person picks which first.
  const [changing, setChanging] = useState<ProjectConnection | "pick" | null>(
    null,
  );
  const changeable =
    sources.length > 0 && spec && hasChangeableSettings(spec);
  const changeWords = RESOURCE_PICKERS[account.connector_type]
    ? defineSourceText("Change what's synced")
    : defineSourceText("Change settings");
  const scope = scopeSummary(saved, {
    ownerName: account.owner_name,
    isOwner: account.is_owner,
    projectNames,
  });
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);
  const pageHref = connectionAccountHref(projectId, account.id);
  const problem = loginProblem(account, provider, sources);
  const reconnect = RECONNECT_ACTIONS[account.connector_type];
  const reconnectAction = reconnect?.action;
  const upgrade =
    reconnect &&
    draft.allowed_actions.includes(reconnect.action) &&
    !saved.allowed_actions.includes(reconnect.action)
      ? reconnect
      : undefined;

  const run = async (path: string, init: RequestInit) => {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(path, init);
      onChanged();
      return true;
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : defineSourceText("Could not save. Try again."),
      );
      return false;
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    const access = upgrade
      ? {
          ...draft,
          allowed_actions: draft.allowed_actions.filter(
            (action) => action !== upgrade.action,
          ),
        }
      : draft;
    setBusy(true);
    setError(null);
    try {
      if (JSON.stringify(access) !== JSON.stringify(saved)) {
        const updated = await apiFetch<ConnectedAccount>(
          `/connectors/accounts/${account.id}/access`,
          {
            method: "PUT",
            body: JSON.stringify({
              project_id: projectId,
              resource_config: account.resource_config,
              ...access,
            }),
          },
        );
        const confirmed = accessOf(updated);
        setSaved(confirmed);
        setDraft(confirmed);
        onChanged();
      }
      if (upgrade) {
        goToSignIn(
          signInAgainUrl({
            connectorType: account.connector_type,
            accountId: account.id,
            projectId,
            returnTo: connectionAccountHref(projectId, account.id),
            extra: { [upgrade.flag]: "true" },
          }),
        );
      }
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : defineSourceText("Could not save. Try again."),
      );
    } finally {
      setBusy(false);
    }
  };

  const leave = async (navigate: () => void) => {
    if (busy) return;
    if (
      dirty &&
      !(await confirm({
        title: defineSourceText("Discard unsaved permission changes?"),
        confirmLabel: defineSourceText("Discard"),
      }))
    )
      return;
    navigate();
  };

  const disconnect = async () => {
    const ok = await confirm({
      title: defineSourceText("Disconnect {value0}?", {
        value0: account.display_name,
      }),
      description: defineSourceText(
        "Lodge stops using this login everywhere it is shared. Data already brought in stays.",
      ),
      confirmLabel: defineSourceText("Disconnect"),
      variant: "destructive",
    });
    if (!ok) return;
    if (
      await run(
        `/connectors/accounts/${account.id}?project_id=${encodeURIComponent(projectId)}`,
        { method: "DELETE" },
      )
    )
      onBack();
  };

  return (
    <div className="mx-auto w-full max-w-5xl space-y-6 p-4 sm:p-6">
      <button
        className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
        onClick={() => void leave(onBack)}
      >
        <IconArrowLeft className="size-4" />
        {defineSourceText("Connections")}
      </button>

      <header className="flex flex-wrap items-start gap-4 border-b pb-6">
        <span className="grid size-14 shrink-0 place-items-center rounded-xl border bg-background">
          <ConnectorLogo connectorType={account.connector_type} size={32} />
        </span>
        <div className="min-w-[min(18rem,100%)] flex-1 space-y-2">
          <div>
            <h1 className="text-2xl font-semibold [overflow-wrap:anywhere]">
              {account.display_name}
            </h1>
            <p className="text-sm text-muted-foreground">{provider}</p>
          </div>
          <SignedInAs
            name={account.owner_name}
            login={account.provider_login}
            provider={provider}
            isYou={account.is_owner}
            size="lg"
          />
          <div className="flex flex-wrap items-center gap-2">
            <ScopeBadge scope={scope} size="lg" />
            <span className="text-sm text-muted-foreground">
              {scope.detail}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {!problem && (
            <SignInAgainButton
              account={account}
              spec={spec}
              projectId={projectId}
              returnTo={pageHref}
            />
          )}
          <Button onClick={() => void leave(onBringIn)}>
            <IconPlus className="size-4" />
            {defineSourceText("Bring in data")}
          </Button>
          {account.is_owner && (
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => void disconnect()}
            >
              {defineSourceText("Disconnect")}
            </Button>
          )}
        </div>
      </header>

      {problem && (
        <LoginProblemBanner
          problem={problem}
          account={account}
          spec={spec}
          projectId={projectId}
          returnTo={pageHref}
        />
      )}

      <section className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">
            {defineSourceText("What it can reach")}
          </h2>
          {changeable && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy || !account.is_owner}
              title={
                account.is_owner
                  ? undefined
                  : defineSourceText(
                      "Only {value0} can change what their login syncs. Switch to your own login to choose.",
                      {
                        value0:
                          account.owner_name ?? defineSourceText("its owner"),
                      },
                    )
              }
              onClick={() =>
                setChanging(sources.length === 1 ? sources[0] : "pick")
              }
            >
              {changeWords}
            </Button>
          )}
        </div>
        <LoginReach
          provider={provider}
          spec={spec}
          resourceConfig={account.resource_config}
          accountId={account.id}
          projectId={projectId}
        />
      </section>

      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <section className="min-w-0 space-y-2">
          <h2 className="text-base font-semibold">
            {defineSourceText("What Lodge can do")}
          </h2>
          <CapabilityPanel
            provider={provider}
            reads={profile?.reads ?? []}
            changes={changes}
            value={draft}
            onChange={account.is_owner && !busy ? setDraft : undefined}
            policy={data.policy}
            grantedActions={saved.allowed_actions}
            reconnectAction={reconnectAction}
          />
        </section>
        <aside className="min-w-0 space-y-3">
          <h2 className="text-base font-semibold">
            {defineSourceText("Who can use it")}
          </h2>
          <AudiencePicker
            value={draft}
            onChange={setDraft}
            projects={projects}
            projectId={projectId}
            canShareTenant={data.canShareTenant}
            policy={data.policy}
            ownerName={account.is_owner ? undefined : account.owner_name}
            disabled={!account.is_owner || busy}
          />
          {!account.is_owner && (
            <p className="text-sm text-muted-foreground">
              {defineSourceText(
                "Only {value0} can change who can use this login or what it can do.",
                { value0: account.owner_name ?? defineSourceText("its owner") },
              )}
            </p>
          )}
        </aside>
      </div>

      {account.is_owner && (
        <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-2 border-y bg-background py-3">
          <div aria-live="polite">
            <Pill tone={dirty ? "warn" : "neutral"}>
              {dirty
                ? defineSourceText("Unsaved changes")
                : defineSourceText("Saved")}
            </Pill>
          </div>
          {upgrade?.action === SHEETS_UPDATE && (
            <span role="status" className="text-sm text-muted-foreground">
              {defineSourceText(
                "Sign in with the same Google account and allow Drive reading and Sheets editing.",
              )}
            </span>
          )}
          {upgrade?.action === DIRECTORY_UPDATE && (
            <span role="status" className="text-sm text-muted-foreground">
              {defineSourceText(
                "Sign in with the same Google Workspace administrator and allow Lodge to see and manage user accounts.",
              )}
            </span>
          )}
          <div className="flex flex-wrap gap-2">
            {dirty && (
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => setDraft(saved)}
              >
                {defineSourceText("Discard")}
              </Button>
            )}
            <Button disabled={!dirty || busy} onClick={() => void save()}>
              {upgrade
                ? defineSourceText("Save and reconnect {value0}", {
                    value0: provider,
                  })
                : defineSourceText("Save changes")}
            </Button>
          </div>
          {error && (
            <p role="alert" className="w-full text-sm text-destructive">
              {error}
            </p>
          )}
        </div>
      )}

      <section className="space-y-2">
        <h2 className="text-base font-semibold">
          {defineSourceText("Used in this project")}
        </h2>
        {sources.length === 0 ? (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-dashed p-4 text-sm">
            <span className="min-w-0 flex-1 text-muted-foreground">
              {account.status === "configuring"
                ? defineSourceText(
                    "Signed in. Choose what to bring in from {value0} to finish.",
                    { value0: provider },
                  )
                : defineSourceText(
                    "Nothing from this login comes into this project yet.",
                  )}
            </span>
            <Button size="sm" onClick={() => void leave(onBringIn)}>
              {defineSourceText("Choose what to bring in")}
            </Button>
          </div>
        ) : (
          <ul className="divide-y rounded-lg border">
            {sources.map((source) => (
              <SourceRow
                key={source.id}
                source={source}
                sync={syncs[source.id]}
                onOpen={() => void leave(() => onOpenSource(source))}
              />
            ))}
          </ul>
        )}
      </section>
      {changing === "pick" && (
        <Dialog open onOpenChange={(open) => !open && setChanging(null)}>
          <DialogContent>
            <DialogTitle>{changeWords}</DialogTitle>
            <p className="text-sm text-muted-foreground">
              {defineSourceText("Choose the one to change.")}
            </p>
            <ul className="max-h-[60vh] divide-y overflow-y-auto rounded-lg border">
              {sources.map((source) => (
                <SourceRow
                  key={source.id}
                  source={source}
                  sync={syncs[source.id]}
                  onOpen={() => setChanging(source)}
                />
              ))}
            </ul>
          </DialogContent>
        </Dialog>
      )}
      {changing && changing !== "pick" && spec && (
        <ChangeSourceDialog
          source={changing}
          account={account}
          spec={spec}
          projectId={projectId}
          onClose={() => setChanging(null)}
          onSaved={onChanged}
        />
      )}
    </div>
  );
}
