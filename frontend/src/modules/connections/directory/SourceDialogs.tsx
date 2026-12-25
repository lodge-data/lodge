import { useState } from "react";

import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Disclosure } from "@/components/ui/disclosure";
import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { ReachPicker } from "@/modules/admin/connectors/connectorSetup/ReachPicker";
import { ResourceBrowser } from "@/modules/admin/connectors/connectorSetup/ResourceBrowser";
import { canBrowseAccount } from "@/modules/admin/connectors/connectorSetup/resourcePickers";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { ProjectConnection } from "../useProjectConnections";
import { differentAccounts, groupByProviderAccount } from "./loginIdentity";
import { ReducedAccessNotice } from "./ReducedAccessNotice";
import { reducedAccessLost } from "./reducedAccess";
import { scopeSummary } from "./scopeSummary";

/** Change what an existing source syncs, within what its login reaches. */
export function ChangeSyncDialog({
  source,
  account,
  spec,
  projectId,
  onClose,
  onSaved,
}: {
  source: ProjectConnection & { config_json?: SchemaFormValue | null };
  account: ConnectedAccount;
  spec: ConnectorTypeSpec;
  projectId: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [config, setConfig] = useState<SchemaFormValue>(source.config_json ?? {});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/connectors/${source.id}`, {
        method: "PATCH",
        body: JSON.stringify({ config_json: config }),
      });
      onSaved();
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : defineSourceText("Could not save."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-4xl overflow-y-auto">
        <DialogTitle>
          {defineSourceText("What {value0} syncs", { value0: source.display_name })}
        </DialogTitle>
        {canBrowseAccount(account, spec.connector_type) ? (
          <ResourceBrowser
            accountId={account.id}
            projectId={projectId}
            provider={spec.connector_type}
            providerName={spec.display_name}
            value={config}
            onChange={setConfig}
          />
        ) : (
          <ReachPicker
            provider={spec.connector_type}
            providerName={spec.display_name}
            reach={account.resource_config}
            value={config}
            onChange={setConfig}
            accountId={account.id}
            projectId={projectId}
          />
        )}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            {defineSourceText("Cancel")}
          </Button>
          <Button disabled={busy} onClick={() => void save()}>
            {defineSourceText("Save")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Move a source to another login of the same service, keeping its setup. */
export function SwitchLoginDialog({
  source,
  spec,
  accounts,
  projectNames,
  onClose,
  onSwitched,
  onConnectNew,
  onAskTeammate,
}: {
  source: ProjectConnection;
  spec: ConnectorTypeSpec | undefined;
  accounts: ConnectedAccount[];
  projectNames: Map<string, string>;
  onClose: () => void;
  onSwitched: () => void;
  onConnectNew: () => void;
  /** Ask a teammate to sign in so this source can move to their login. */
  onAskTeammate: () => void;
}) {
  const provider = spec?.display_name ?? source.connector_type;
  const current = accounts.find((item) => item.id === source.account_id);
  const listed = accounts.filter(
    (item) =>
      item.connector_type === source.connector_type &&
      (item.id === source.account_id || item.status === "active"),
  );
  const options = listed.filter((item) => item.id !== source.account_id);
  const groups = groupByProviderAccount(listed);
  const namedGroups = groups.filter((group) => group.login !== null);
  const unnamedAccounts = groups
    .filter((group) => group.login === null)
    .flatMap((group) => group.accounts);
  const defaultChoice =
    namedGroups.flatMap((g) => g.accounts).find((item) => item.id !== source.account_id)?.id ??
    options[0]?.id ??
    "";
  const [chosen, setChosen] = useState<string>(defaultChoice);
  const [lost, setLost] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const switchTo = async (accept: boolean) => {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/connectors/${source.id}/account`, {
        method: "POST",
        body: JSON.stringify({ account_id: chosen, accept_reduced_access: accept }),
      });
      onSwitched();
      onClose();
    } catch (reason) {
      const reduced = reducedAccessLost(reason);
      if (reduced) {
        setLost(reduced);
      } else {
        setError(
          reason instanceof Error ? reason.message : defineSourceText("Could not switch."),
        );
      }
    } finally {
      setBusy(false);
    }
  };

  const selectedAccount = options.find((item) => item.id === chosen);
  const switchesProviderAccount = Boolean(
    selectedAccount &&
      differentAccounts(selectedAccount.provider_login, current?.provider_login),
  );

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogTitle className="pr-8">
          {defineSourceText("Switch account for {value0}", { value0: source.display_name })}
        </DialogTitle>
        <p className="text-sm text-muted-foreground">
          {defineSourceText(
            "{value0} keeps what it syncs, its pipelines, and data already here. Pick a different {value1} account to change what Lodge can read, or pick another Lodge owner on the same {value1} account.",
            { value0: source.display_name, value1: provider },
          )}
        </p>
        {options.length === 0 ? (
          <p className="rounded-lg border border-dashed p-3 text-sm">
            {defineSourceText("No other {value0} account is connected to this project yet.", {
              value0: provider,
            })}
          </p>
        ) : (
          <div className="max-h-[55vh] space-y-3 overflow-y-auto">
            {namedGroups.length > 0 && (
              <ul className="space-y-3">
                {namedGroups.map((group) => {
                  const isDifferent = differentAccounts(group.login, current?.provider_login);
                  const isSame = Boolean(
                    group.login && current?.provider_login && !isDifferent,
                  );
                  return (
                    <li key={group.login ?? group.accounts[0].id} className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-full border bg-surface-raised px-2 py-0.5 text-caption font-medium text-muted-foreground">
                          {isDifferent
                            ? defineSourceText("Different {value0} account", { value0: provider })
                            : isSame
                              ? defineSourceText("Same {value0} account", { value0: provider })
                              : defineSourceText("{value0} account", { value0: provider })}
                        </span>
                        <p className="text-sm font-medium [overflow-wrap:anywhere]">
                          {group.login}
                        </p>
                      </div>
                      {isDifferent ? (
                        <p className="text-xs text-amber-700 [overflow-wrap:anywhere] dark:text-amber-300">
                          {defineSourceText(
                            "Changes the {value0} account Lodge reads from. Items shared only with {value1} may stop syncing.",
                            { value0: provider, value1: current?.provider_login ?? "" },
                          )}
                        </p>
                      ) : isSame && group.accounts.length > 1 ? (
                        <p className="text-xs text-muted-foreground">
                          {defineSourceText(
                            "Keeps the same {value0} access. Only changes which Lodge teammate owns and can reconnect it.",
                            { value0: provider },
                          )}
                        </p>
                      ) : null}
                      <ul className="space-y-1.5">
                        {group.accounts.map((item) => (
                          <LoginOption
                            key={item.id}
                            item={item}
                            inUse={item.id === source.account_id}
                            chosen={chosen === item.id}
                            projectNames={projectNames}
                            onChoose={() => {
                              setChosen(item.id);
                              setLost(null);
                            }}
                          />
                        ))}
                      </ul>
                    </li>
                  );
                })}
              </ul>
            )}
            {unnamedAccounts.length > 0 &&
              (namedGroups.length > 0 ? (
                <Disclosure
                  summary={
                    unnamedAccounts.length === 1
                      ? defineSourceText("1 older login without a recorded {value0} email", {
                          value0: provider,
                        })
                      : defineSourceText("{value0} older logins without a recorded {value1} email", {
                          value0: unnamedAccounts.length,
                          value1: provider,
                        })
                  }
                >
                  <ul className="space-y-1.5 pt-1.5">
                    {unnamedAccounts.map((item) => (
                      <LoginOption
                        key={item.id}
                        item={item}
                        inUse={item.id === source.account_id}
                        chosen={chosen === item.id}
                        projectNames={projectNames}
                        showLegacyName
                        onChoose={() => {
                          setChosen(item.id);
                          setLost(null);
                        }}
                      />
                    ))}
                  </ul>
                </Disclosure>
              ) : (
                <div className="space-y-1.5">
                  <p className="text-xs text-muted-foreground">
                    {defineSourceText(
                      "These older {value0} logins have not reported their email yet. Connect a different {value0} account below if you are not sure which one to pick.",
                      { value0: provider },
                    )}
                  </p>
                  <ul className="space-y-1.5">
                    {unnamedAccounts.map((item) => (
                      <LoginOption
                        key={item.id}
                        item={item}
                        inUse={item.id === source.account_id}
                        chosen={chosen === item.id}
                        projectNames={projectNames}
                        showLegacyName
                        onChoose={() => {
                          setChosen(item.id);
                          setLost(null);
                        }}
                      />
                    ))}
                  </ul>
                </div>
              ))}
          </div>
        )}
        {lost && <ReducedAccessNotice lost={lost} spec={spec} />}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex flex-wrap justify-between gap-2">
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={onConnectNew}>
              {defineSourceText("Connect a different {value0} account", { value0: provider })}
            </Button>
            <Button variant="outline" onClick={onAskTeammate}>
              {defineSourceText("Ask a Lodge teammate")}
            </Button>
          </div>
          <div className="ml-auto flex gap-2">
            <Button variant="ghost" onClick={onClose}>
              {defineSourceText("Cancel")}
            </Button>
            <Button
              disabled={!chosen || busy}
              onClick={() => void switchTo(lost !== null)}
            >
              {lost
                ? defineSourceText("Switch anyway")
                : switchesProviderAccount
                  ? defineSourceText("Switch {value0} account", { value0: provider })
                  : defineSourceText("Change Lodge owner")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** One Lodge owner under a provider account: who owns it in Lodge and where it can be used. */
function LoginOption({
  item,
  inUse,
  chosen,
  projectNames,
  showLegacyName = false,
  onChoose,
}: {
  item: ConnectedAccount;
  inUse: boolean;
  chosen: boolean;
  projectNames: Map<string, string>;
  showLegacyName?: boolean;
  onChoose: () => void;
}) {
  const scope = scopeSummary(item, {
    ownerName: item.owner_name,
    isOwner: item.is_owner,
    projectNames,
  });
  const who = item.is_owner ? defineSourceText("you") : (item.owner_name ?? defineSourceText("a teammate"));
  return (
    <li>
      <label
        className={cn(
          "flex items-start gap-3 rounded-lg border p-3 transition-colors duration-150 focus-within:ring-2 focus-within:ring-ring",
          inUse
            ? "cursor-default border-border bg-surface-sunken"
            : chosen
              ? "cursor-pointer selection-glass text-foreground"
              : "cursor-pointer border-border bg-background hover:border-selection-border hover:bg-surface-hover",
        )}
      >
        <input
          type="radio"
          className="sr-only"
          name="switch-login"
          checked={chosen}
          disabled={inUse}
          onChange={onChoose}
        />
        <span
          aria-hidden
          className={cn(
            "mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border",
            chosen
              ? "border-foreground bg-foreground"
              : "border-muted-foreground/50 bg-background",
            inUse && "opacity-50",
          )}
        >
          {chosen && <span className="size-1.5 rounded-full bg-background" />}
        </span>
        <span className="min-w-0 flex-1 space-y-1">
          <span className="flex flex-wrap items-center gap-2 text-body">
            <span className="font-medium [overflow-wrap:anywhere]">
              {defineSourceText("Lodge owner: {value0}", { value0: who })}
            </span>
            {inUse && (
              <span className="rounded-full border bg-background px-2 py-0.5 text-caption text-muted-foreground">
                {defineSourceText("In use now")}
              </span>
            )}
          </span>
          {showLegacyName && (
            <span className="block text-label text-muted-foreground [overflow-wrap:anywhere]">
              {item.display_name}
            </span>
          )}
          <span className="block text-label text-muted-foreground">{scope.detail}</span>
        </span>
      </label>
    </li>
  );
}
