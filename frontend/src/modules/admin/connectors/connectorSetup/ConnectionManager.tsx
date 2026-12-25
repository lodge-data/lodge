import { ConnectionCredentialsDialog } from "@/modules/connections/ConnectionCredentialsDialog";
import { defineSourceText } from "@/lib/i18n";
import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { ConnectionAccessStep } from "./ConnectionAccessStep";
import type { ConnectedAccount, ConnectionPolicy } from "./types";
import { useConfirm } from "@/providers/ConfirmProvider";
import { connectionsHref } from "@/modules/connections/connectionLinks";
import { SignedInAs } from "@/modules/connections/directory/SignedInAs";
import { SignInAgainButton } from "@/modules/connections/directory/SignInAgain";

type Account = ConnectedAccount;
interface ConnectionUse {
  account_id: string | null;
  display_name: string;
}
interface AccountsRead {
  accounts: Account[];
  policy: ConnectionPolicy;
  can_share_tenant: boolean;
  supported_actions: Record<string, string[]>;
}

export function ConnectionManager({
  projectId,
  projects,
  onClose,
  onConnect,
  connectorType,
  initialAccountId,
}: {
  projectId: string;
  projects: { id: string; name: string }[];
  onClose: () => void;
  onConnect: () => void;
  connectorType?: string;
  initialAccountId?: string;
}) {
  const confirm = useConfirm();
  const POLICY_LABELS: Record<keyof ConnectionPolicy, string> = {
    allow_personal: defineSourceText("Personal connections"),
    allow_sharing: defineSourceText("Shared connections"),
    allow_writes: defineSourceText("Changes in connected services"),
    allow_background: defineSourceText("Unattended pipelines"),
  };
  const [read, setRead] = useState<AccountsRead | null>(null);
  const [specs, setSpecs] = useState<ConnectorTypeSpec[]>([]);
  const [uses, setUses] = useState<ConnectionUse[]>([]);
  const [credentials, setCredentials] = useState<Account | null>(null);
  const [editing, setEditing] = useState<Account | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      apiFetch<AccountsRead>(
        `/connectors/accounts?project_id=${encodeURIComponent(projectId)}`,
        { signal: controller.signal },
      ),
      apiFetch<ConnectorTypeSpec[]>("/connectors/types", {
        signal: controller.signal,
      }),
      apiFetch<ConnectionUse[]>(
        `/connectors?project_id=${encodeURIComponent(projectId)}`,
        { signal: controller.signal },
      ),
    ])
      .then(([accounts, types, connections]) => {
        setRead(accounts);
        setSpecs(types);
        setUses(connections);
      })
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Could not load connections."),
          );
      });
    return () => controller.abort();
  }, [projectId, version]);
  const save = async (path: string, method: string, body?: unknown) => {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(path, {
        method,
        ...(body ? { body: JSON.stringify(body) } : {}),
      });
      setEditing(null);
      setVersion((value) => value + 1);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Could not save connection access."),
      );
    } finally {
      setBusy(false);
    }
  };
  const spec = specs.find(
    (item) => item.connector_type === editing?.connector_type,
  );
  const accounts =
    read?.accounts.filter(
      (item) =>
        (!connectorType || item.connector_type === connectorType) &&
        ["active", "configuring", "revoked"].includes(item.status),
    ) ?? [];
  const returnTo = connectionsHref(projectId);
  if (credentials)
    return (
      <ConnectionCredentialsDialog
        connectorId={credentials.id}
        accountProjectId={projectId}
        name={credentials.display_name}
        spec={specs.find(
          (item) => item.connector_type === credentials.connector_type,
        )}
        onClose={() => setCredentials(null)}
        onSaved={() => setVersion((value) => value + 1)}
        onManageAccounts={() => setCredentials(null)}
      />
    );
  if (editing && spec && read)
    return (
      <ConfigurationWalkthrough
        open
        onOpenChange={(open) => {
          if (!open) setEditing(null);
        }}
        title={editing.display_name}
        steps={["Connection access"]}
        step={0}
        busy={busy}
        error={error}
        onBack={() => setEditing(null)}
        onContinue={() => undefined}
        onSubmit={() =>
          void save(`/connectors/accounts/${editing.id}/access`, "PUT", {
            project_id: projectId,
            resource_config: editing.resource_config,
            audience: editing.audience,
            project_ids: editing.project_ids,
            allowed_actions: editing.allowed_actions,
            background_enabled: editing.background_enabled,
          })
        }
        submitLabel={defineSourceText("Save access")}
      >
        <ConnectionAccessStep
          value={editing}
          onChange={(value) => setEditing({ ...editing, ...value })}
          projects={projects}
          projectId={projectId}
          canShareTenant={read.can_share_tenant}
          spec={spec}
          policy={read.policy}
          supportedActions={
            read.accounts.find((item) => item.id === editing.id)
              ?.allowed_actions ?? ["read"]
          }
        />
        <p className="text-xs text-muted-foreground">
          {defineSourceText(
            "To authorize additional actions or resources, connect the account again.",
          )}
        </p>
      </ConfigurationWalkthrough>
    );
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        className="max-h-[85vh] overflow-y-auto sm:max-w-2xl"
      >
        <div className="flex items-center justify-between gap-3 pr-6">
          <DialogTitle>{defineSourceText("Connected accounts")}</DialogTitle>
          <Button size="sm" onClick={onConnect}>
            {defineSourceText("Connect account")}
          </Button>
        </div>
        {error && (
          <p role="alert" className="text-sm">
            {error}{" "}
            <button
              className="underline"
              onClick={() => setVersion((n) => n + 1)}
            >
              {defineSourceText("Try again")}
            </button>
          </p>
        )}
        {!read ? (
          <p role="status">{defineSourceText("Loading…")}</p>
        ) : (
          <>
            <div className="max-h-80 overflow-x-auto overflow-y-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b">
                    <th className="py-2">{defineSourceText("Account")}</th>
                    <th>{defineSourceText("Access")}</th>
                    <th>
                      <span className="sr-only">
                        {defineSourceText("Actions")}
                      </span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {accounts.map((account) => (
                    <AccountRow
                      key={account.id}
                      account={account}
                      spec={specs.find(
                        (item) => item.connector_type === account.connector_type,
                      )}
                      usedBy={uses
                        .filter((item) => item.account_id === account.id)
                        .map((item) => item.display_name)}
                      highlighted={account.id === initialAccountId}
                      projectId={projectId}
                      returnTo={returnTo}
                      busy={busy}
                      canDisconnect={
                        account.status !== "revoked" &&
                        (account.is_owner || read.can_share_tenant)
                      }
                      onCredentials={() => setCredentials(account)}
                      onEditAccess={() => setEditing(account)}
                      onDisconnect={async () => {
                        if (
                          !(await confirm({
                            title: defineSourceText("Disconnect account?"),
                            description: defineSourceText(
                              "This stops future access through this connection. Previously imported data remains in Lodge.",
                            ),
                            confirmLabel: defineSourceText("Disconnect"),
                            variant: "destructive",
                          }))
                        )
                          return;
                        await save(
                          `/connectors/accounts/${account.id}?project_id=${encodeURIComponent(projectId)}`,
                          "DELETE",
                        );
                      }}
                    />
                  ))}
                </tbody>
              </table>
            </div>
            {accounts.length === 0 && (
              <p className="text-sm text-muted-foreground">
                {defineSourceText("No accounts connected yet.")}
              </p>
            )}
            {read.can_share_tenant && (
              <details className="border-t pt-3">
                <summary className="cursor-pointer text-sm">
                  {defineSourceText("Organization connection policy")}
                </summary>
                <fieldset className="space-y-2 py-3">
                  <legend className="sr-only">
                    {defineSourceText("Allowed connection access")}
                  </legend>
                  {(
                    Object.keys(POLICY_LABELS) as (keyof ConnectionPolicy)[]
                  ).map((key) => (
                    <label
                      key={key}
                      className="flex items-center gap-2 text-sm"
                    >
                      <input
                        type="checkbox"
                        checked={read.policy[key]}
                        onChange={(event) =>
                          setRead({
                            ...read,
                            policy: {
                              ...read.policy,
                              [key]: event.target.checked,
                            },
                          })
                        }
                      />
                      {POLICY_LABELS[key]}
                    </label>
                  ))}
                </fieldset>
                <p className="mb-3 text-xs text-muted-foreground">
                  {defineSourceText(
                    "Disabling access also stops existing connections from using it.",
                  )}
                </p>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    void save("/connectors/accounts/policy", "PUT", {
                      project_id: projectId,
                      ...read.policy,
                    })
                  }
                >
                  {defineSourceText("Save policy")}
                </Button>
              </details>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** One login: whose it is, what uses it here, and every action on it in the row. */
function AccountRow({
  account,
  spec,
  usedBy,
  highlighted,
  projectId,
  returnTo,
  busy,
  canDisconnect,
  onCredentials,
  onEditAccess,
  onDisconnect,
}: {
  account: Account;
  spec: ConnectorTypeSpec | undefined;
  usedBy: string[];
  highlighted: boolean;
  projectId: string;
  returnTo: string;
  busy: boolean;
  canDisconnect: boolean;
  onCredentials: () => void;
  onEditAccess: () => void;
  onDisconnect: () => void;
}) {
  const hasKey = Object.keys(spec?.credentials_schema?.properties ?? {}).length > 0;
  const revoked = account.status === "revoked";
  return (
    <tr className={highlighted ? "border-b bg-surface-selected" : "border-b"}>
      <td className="space-y-0.5 py-2 pr-3 align-top [overflow-wrap:anywhere]">
        <span className="block font-medium">{account.display_name}</span>
        <SignedInAs
          name={account.owner_name}
          login={account.provider_login}
          provider={spec?.display_name ?? account.connector_type}
          isYou={account.is_owner}
        />
        {revoked && (
          <span className="block text-xs font-medium text-destructive">
            {defineSourceText("Access revoked. Nothing on it syncs.")}
          </span>
        )}
        {account.status === "configuring" && (
          <span className="block text-xs text-muted-foreground">
            {defineSourceText("Setup unfinished")}
          </span>
        )}
        <span className="block text-xs text-muted-foreground">
          {usedBy.length === 0
            ? defineSourceText("Not used in this project")
            : defineSourceText("Used by {value0}", { value0: usedBy.join(", ") })}
        </span>
      </td>
      <td className="py-2 align-top">
        {account.audience === "personal"
          ? defineSourceText("Only me")
          : account.audience === "tenant"
            ? defineSourceText("Organization")
            : defineSourceText("Selected projects")}
      </td>
      <td className="py-2 align-top">
        <div className="flex flex-wrap justify-end gap-2">
          {spec?.supports_oauth ? (
            <SignInAgainButton
              account={account}
              spec={spec}
              projectId={projectId}
              returnTo={returnTo}
              variant={revoked ? "default" : "outline"}
              size="sm"
            />
          ) : (
            account.is_owner &&
            hasKey && (
              <Button size="sm" variant="outline" onClick={onCredentials}>
                {defineSourceText("Update credentials")}
              </Button>
            )
          )}
          {account.is_owner && (
            <Button size="sm" variant="outline" onClick={onEditAccess}>
              {defineSourceText("Edit access")}
            </Button>
          )}
          {canDisconnect && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={onDisconnect}>
              {defineSourceText("Disconnect")}
            </Button>
          )}
        </div>
        {!account.is_owner && (
          <p className="mt-1 text-right text-xs text-muted-foreground">
            {defineSourceText("Only {value0} can sign in again or change access.", {
              value0: account.owner_name ?? defineSourceText("its owner"),
            })}
          </p>
        )}
      </td>
    </tr>
  );
}
