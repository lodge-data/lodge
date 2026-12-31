import { useState } from "react";
import { IconArrowLeft } from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { defineSourceText } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { PRIVATE_ACCESS } from "@/modules/admin/connectors/connectorSetup/types";
import { useConfirm } from "@/providers/ConfirmProvider";
import { signInFor } from "../connectionCredentialsModel";
import type {
  ProjectConnection,
  ProjectConnectionsData,
} from "../useProjectConnections";
import { SelectionDetails, SelectionSummary } from "@/modules/admin/connectors/connectorSetup/SelectionSummary";
import { useLoginPaths } from "@/modules/admin/connectors/connectorSetup/useLoginPaths";
import { CapabilityPanel } from "./CapabilityPanel";
import { ingestRules } from "./ingestRules";
import { ConnectionUsedBy } from "./PipelinesUsingConnection";
import { WhatComesIn } from "./LoginReach";
import { ChangeSourceDialog } from "./ChangeSourceDialog";
import { hasChangeableSettings } from "./changeSource";
import { SwitchLoginDialog } from "./SourceDialogs";
import { ScopeBadge } from "./connectionScope";
import { SignedInAs } from "./SignedInAs";
import { changeCapabilities, connectorProfile } from "./connectorCapabilities";
import { scopeSummary } from "./scopeSummary";
import { chosenResources } from "./syncInventory";
import { lastSyncLabel, sourceStatus } from "./sourceStatus";
import { SyncWarnings } from "../SyncWarnings";
import type { LoginChange } from "../syncWarningList";
import { connectionHref } from "../connectionLinks";
import type { ConnectionSync } from "../useConnectionSyncs";
import { authorizeHref, differentAccounts } from "./loginIdentity";
import { canSignInAgain, signInFixes } from "./loginProblem";
import { SignInAgainButton } from "./SignInAgain";

/**
 * One thing coming into this project. A source with its own saved key, or one
 * that needs no sign-in at all, belongs to this project alone, so its page
 * says that, what it reads, how it is doing, and what you can do about it.
 */
export function SourceDetailView({
  source,
  spec,
  data,
  projectId,
  projectNames,
  onBack,
  onChanged,
  onSignInDetails,
  onFinishSetup,
  onOpenAccount,
  onConnectNew,
  onAskTeammate,
  sync,
}: {
  source: ProjectConnection;
  spec: ConnectorTypeSpec | undefined;
  data: ProjectConnectionsData;
  projectId: string;
  projectNames: Map<string, string>;
  onBack: () => void;
  onChanged: () => void;
  onSignInDetails: () => void;
  onFinishSetup: () => void;
  onOpenAccount: (accountId: string) => void;
  /** Open this connector's page to sign in with another login. */
  onConnectNew: () => void;
  /** Ask a teammate to put this source on their own login. */
  onAskTeammate: () => void;
  /** A sync started after signing its login in again. */
  sync?: ConnectionSync;
}) {
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const provider = spec?.display_name ?? source.connector_type;
  const profile = spec ? connectorProfile(spec) : null;
  const signIn = signInFor(spec);
  const status = sourceStatus(source, sync);
  const account = data.accounts.find((item) => item.id === source.account_id);
  // The header's Sign in again is this login's one sign-in action. The rail
  // keeps its Sign-in section only for keys, teammates' logins and setup.
  const signsInAgainAbove =
    account !== undefined &&
    canSignInAgain(account, spec) &&
    signIn === "provider" &&
    !spec?.api_key_alternative &&
    !spec?.has_connection_setup;
  const [dialog, setDialog] = useState<"sync" | "switch" | null>(null);
  const chosen = chosenResources(source, account);
  // Without the type's spec there is no picker to offer, as before.
  const picker = spec ? chosen.picker : undefined;
  const { items: chosenItems, files: chosenFiles, labels } = chosen;
  const changeable = Boolean(spec && hasChangeableSettings(spec));
  const mayChange = account ? account.is_owner : !source.account_id;
  const config = (source.config_json ?? {}) as Record<string, unknown>;
  const { paths, loading: pathsLoading, error: pathsError } = useLoginPaths(
    source.account_id,
    projectId,
    spec?.connector_type,
    source.id,
  );
  const rules = ingestRules(config);
  const loginChange = switchedLogin(
    account?.provider_login ?? source.provider_login,
    account ? account.previous_provider_login : source.previous_provider_login,
  );
  const scope = scopeSummary(account ?? { audience: "projects", project_ids: [projectId] }, {
    isOwner: account?.is_owner ?? false,
    ownerName: account?.owner_name,
    projectNames,
  });

  const run = async (path: string, init: RequestInit, done: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiFetch(path, init);
      setNotice(done);
      onChanged();
      return true;
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : defineSourceText("That didn't work. Try again."),
      );
      return false;
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    const ok = await confirm({
      title: defineSourceText("Remove {value0} from this project?", {
        value0: source.display_name,
      }),
      description: defineSourceText(
        "Pipelines that use it can no longer sync it, and its saved sign-in is deleted. Data already brought in stays.",
      ),
      confirmLabel: defineSourceText("Remove"),
      variant: "destructive",
    });
    if (!ok) return;
    if (
      await run(
        `/connectors/${source.id}`,
        { method: "DELETE" },
        defineSourceText("Removed."),
      )
    )
      onBack();
  };

  return (
    <div className="mx-auto w-full max-w-5xl space-y-6 p-4 sm:p-6">
      <button
        className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
        onClick={onBack}
      >
        <IconArrowLeft className="size-4" />
        {defineSourceText("Connections")}
      </button>

      <header className="flex flex-wrap items-start gap-4 border-b pb-6">
        <span className="grid size-14 shrink-0 place-items-center rounded-xl border bg-background">
          <ConnectorLogo connectorType={source.connector_type} size={32} />
        </span>
        <div className="min-w-[min(18rem,100%)] flex-1 space-y-2">
          <div>
            <h1 className="text-2xl font-semibold [overflow-wrap:anywhere]">{source.display_name}</h1>
            <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]">
              {account
                ? account.display_name === provider
                  ? provider
                  : defineSourceText("{value0} · through {value1}", {
                      value0: provider,
                      value1: account.display_name,
                    })
                : signIn === "none"
                  ? defineSourceText("{value0} · Public data, no sign-in", { value0: provider })
                  : defineSourceText("{value0} · Key saved in this project", {
                      value0: provider,
                    })}
            </p>
          </div>
          {account ? (
            <SignedInAs
              name={account.owner_name}
              login={account.provider_login}
              provider={provider}
              isYou={account.is_owner}
              size="lg"
            />
          ) : (
            <SignedInAs
              kind={signIn === "none" ? "public" : "key"}
              name={source.credentials_saved_by_name}
              login={source.provider_login}
              provider={provider}
              size="lg"
            />
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={status.tone}>{status.label}</Pill>
            <span className="text-sm text-muted-foreground">{lastSyncLabel(source)}</span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {account && (
            <SignInAgainButton
              account={account}
              spec={spec}
              projectId={projectId}
              returnTo={connectionHref(projectId, source.id)}
              variant={
                signInFixes(source) && !(loginChange && account.is_owner && signIn === "provider")
                  ? "default"
                  : "outline"
              }
            />
          )}
          {changeable && (
            <Button
              variant="outline"
              disabled={busy || !mayChange}
              title={
                mayChange
                  ? undefined
                  : defineSourceText(
                      "Only {value0} can change what their login syncs. Switch to your own login to choose.",
                      { value0: account?.owner_name ?? defineSourceText("its owner") },
                    )
              }
              onClick={() => setDialog("sync")}
            >
              {picker
                ? defineSourceText("Change what's synced")
                : defineSourceText("Change settings")}
            </Button>
          )}
          {signIn !== "none" && (
            <Button variant="outline" disabled={busy} onClick={() => setDialog("switch")}>
              {defineSourceText("Switch account")}
            </Button>
          )}
          <Button variant="outline" disabled={busy} onClick={() => void remove()}>
            {defineSourceText("Remove")}
          </Button>
        </div>
      </header>

      <SyncWarnings
        summary={source.last_sync_summary}
        loginChange={loginChange}
        ownerName={account && !account.is_owner ? account.owner_name : null}
        onSignInAs={
          account?.is_owner && signIn === "provider"
            ? (login) =>
                window.location.assign(
                  authorizeHref(source.connector_type, {
                    project_id: projectId,
                    account_id: account.id,
                    switch_to: login,
                    next: connectionHref(projectId, source.id),
                  }),
                )
            : undefined
        }
        onSwitchAccount={signIn !== "none" ? () => setDialog("switch") : undefined}
        onPickReplacements={
          changeable && mayChange ? () => setDialog("sync") : undefined
        }
      />

      {notice && (
        <p role="status" className="text-sm text-emerald-700 dark:text-emerald-400">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {picker && (
        <section className="space-y-2">
          <h2 className="text-base font-semibold">{defineSourceText("What it syncs")}</h2>
          <SelectionSummary
            everything={chosenItems.length === 0 && chosenFiles.length === 0}
            picker={picker}
            providerName={provider}
            items={chosenItems}
            files={chosenFiles}
            labels={labels}
            details={
              chosenItems.length + chosenFiles.length > 0 ? (
                <SelectionDetails
                  items={chosenItems}
                  files={chosenFiles}
                  labels={labels}
                  paths={paths}
                  loading={pathsLoading}
                  error={pathsError}
                  picker={picker}
                  config={chosen.config}
                />
              ) : null
            }
          />
          {rules.configured && (
            <WhatComesIn
              rules={rules}
              provider={provider}
              labels={labels}
              paths={paths}
              loading={pathsLoading}
            />
          )}
        </section>
      )}

      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <section className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold">{defineSourceText("What Lodge can do")}</h2>
            {account?.is_owner && (
              <Button size="sm" variant="outline" onClick={() => onOpenAccount(account.id)}>
                {defineSourceText("Manage permissions")}
              </Button>
            )}
          </div>
          {profile && <p className="text-sm leading-6">{profile.description}</p>}
          <CapabilityPanel
            provider={provider}
            reads={profile?.reads ?? []}
            // Through a login it may do what that login allows; a key or
            // public source saved here only reads.
            changes={
              account && spec
                ? changeCapabilities(spec, data.supportedActions[spec.connector_type] ?? ["read"])
                : []
            }
            value={
              account ?? {
                ...PRIVATE_ACCESS,
                audience: "projects",
                project_ids: [projectId],
                // A key saved here has no login of its own to limit
                // unattended use; only the tenant's policy does.
                background_enabled: data.policy.allow_background,
              }
            }
            policy={data.policy}
          />
        </section>
        <aside className="min-w-0 space-y-4">
          <ConnectionUsedBy source={source} projectId={projectId} />
          <section className="space-y-2">
            <h2 className="text-base font-semibold">{defineSourceText("Who can use it")}</h2>
            <ScopeBadge size="lg" scope={scope} />
            <p className="text-sm text-muted-foreground">{scope.detail}</p>
          </section>
          {!signsInAgainAbove && (
            <section className="space-y-2">
              <h2 className="text-base font-semibold">{defineSourceText("Sign-in")}</h2>
              {signIn === "none" ? (
                <p className="text-sm text-muted-foreground">
                  {defineSourceText("Nothing to manage. {value0} is public data.", {
                    value0: provider,
                  })}
                </p>
              ) : account && !account.is_owner ? (
                <p className="text-sm text-muted-foreground">
                  {defineSourceText(
                    "Managed under {value0}'s Lodge account. Only they can reconnect it. Use Switch account to move ownership to your Lodge account or choose another {value1} account.",
                    {
                      value0: account.owner_name ?? defineSourceText("a teammate"),
                      value1: provider,
                    },
                  )}
                </p>
              ) : (
                <Button variant="outline" size="sm" onClick={onSignInDetails}>
                  {spec?.api_key_alternative
                    ? // Sign-in or key: the dialog asks the server which.
                      defineSourceText("Sign-in details")
                    : signIn === "provider"
                      ? defineSourceText("Reconnect {value0}", { value0: provider })
                      : defineSourceText("Update key")}
                </Button>
              )}
              {spec?.has_connection_setup && (
                <Button variant="outline" size="sm" onClick={onFinishSetup}>
                  {defineSourceText("Finish setup")}
                </Button>
              )}
            </section>
          )}
        </aside>
      </div>
      {dialog === "sync" && spec && (
        <ChangeSourceDialog
          source={source}
          account={account}
          spec={spec}
          projectId={projectId}
          onClose={() => setDialog(null)}
          onSaved={onChanged}
        />
      )}
      {dialog === "switch" && (
        <SwitchLoginDialog
          source={source}
          spec={spec}
          accounts={data.accounts}
          projectNames={projectNames}
          onClose={() => setDialog(null)}
          onSwitched={onChanged}
          onConnectNew={onConnectNew}
          onAskTeammate={() => {
            setDialog(null);
            onAskTeammate();
          }}
        />
      )}
    </div>
  );
}

/** The switch of provider account behind the login, when one is recorded. */
function switchedLogin(
  now: string | null | undefined,
  before: string | null | undefined,
): LoginChange | null {
  return now && before && differentAccounts(now, before) ? { now, before } : null;
}
