import { useEffect, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { IconPlus } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Disclosure } from "@/components/ui/disclosure";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveProject } from "@/hooks/useActiveProject";
import { defineSourceText } from "@/lib/i18n";
import { AddConnectorDialog } from "@/modules/admin/connectors/AddConnectorDialog";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { FinishSetupDialog } from "@/modules/admin/connectors/connectorSetup/ConnectionFinishSetup";
import { ConnectionCredentialsDialog } from "@/modules/connections/ConnectionCredentialsDialog";
import {
  CONNECTION_ACCOUNT_PARAM,
  CONNECTION_ALLOW_PARAM,
  CONNECTION_PARAM,
} from "@/modules/connections/connectionLinks";
import { useLoginRequests } from "@/modules/connections/loginRequests";
import { useSignInReturn } from "@/modules/connections/useSignInReturn";
import { AskTeammateDialog } from "@/modules/connections/directory/AskTeammateDialog";
import { LoginRequestsPanel } from "@/modules/connections/directory/LoginRequestsPanel";
import { AccountDetailView } from "@/modules/connections/directory/AccountDetailView";
import { SourceDetailView } from "@/modules/connections/directory/SourceDetailView";
import { LoginMismatchDialog } from "@/modules/connections/directory/LoginMismatchDialog";
import {
  MISMATCH_QUERY_KEYS,
  type LoginMismatch,
  mismatchFromQuery,
  previousLogin,
  readersOf,
} from "@/modules/connections/directory/loginIdentity";
import { signInFixes } from "@/modules/connections/directory/loginProblem";
import { SyncInventoryView } from "@/modules/connections/directory/SyncInventoryView";
import {
  useProjectConnections,
  type ProjectConnection,
} from "@/modules/connections/useProjectConnections";

type View =
  | { kind: "syncs" }
  | {
      kind: "account";
      accountId: string;
      allow?: string;
    }
  | {
      kind: "source";
      sourceId: string;
      from: "account" | "syncs";
    };

interface SetupRequest {
  connectorType: string | null;
  accountId?: string;
  useApiKey?: boolean;
  loginHint?: string;
}

export function ProjectConnectionsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  if (!projectId) return null;
  return <ProjectConnectionsView key={projectId} projectId={projectId} />;
}

function ProjectConnectionsView({ projectId }: { projectId: string }) {
  const { projects } = useActiveProject();
  const { data, error, reload } = useProjectConnections(projectId);
  const requests = useLoginRequests(projectId);
  const syncs = useSignInReturn(data, reload);
  // Sources ticked in the ask dialog while it is open.
  const [asking, setAsking] = useState<string[] | null>(null);
  const [view, setView] = useState<View>({ kind: "syncs" });
  const [params, setParams] = useSearchParams();
  const linked = params.get(CONNECTION_PARAM);
  const linkedAccount = params.get(CONNECTION_ACCOUNT_PARAM);
  const linkedType = params.get("type");
  const linkedAllow = params.get(CONNECTION_ALLOW_PARAM) ?? undefined;
  // A sign-in the OAuth callback refused because it was another account.
  const [mismatch, setMismatch] = useState<LoginMismatch | null>(null);
  const [setup, setSetup] = useState<SetupRequest | null>(null);
  // A link to one connection (`connectionHref`) opens it, then leaves the
  // address clean so going back to the list does not reopen it.
  useEffect(() => {
    if (!linked && !linkedType && !linkedAccount) return;
    setMismatch(mismatchFromQuery(params));
    if (linkedAccount)
      setView({
        kind: "account",
        accountId: linkedAccount,
        allow: linkedAllow,
      });
    else if (linked)
      setView({ kind: "source", sourceId: linked, from: "syncs" });
    else if (linkedType)
      setSetup({ connectorType: linkedType });
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete(CONNECTION_PARAM);
        next.delete(CONNECTION_ACCOUNT_PARAM);
        next.delete(CONNECTION_ALLOW_PARAM);
        next.delete("type");
        for (const key of MISMATCH_QUERY_KEYS) next.delete(key);
        return next;
      },
      { replace: true },
    );
  }, [linked, linkedAccount, linkedAllow, linkedType, params, setParams]);
  const [finishing, setFinishing] = useState<ProjectConnection | null>(null);
  const [editing, setEditing] = useState<ProjectConnection | null>(null);
  const project = projects.find((item) => item.id === projectId);
  const sharingProjects = project
    ? projects.map(({ id, name }) => ({ id, name }))
    : [{ id: projectId, name: defineSourceText("This project") }];
  const projectNames = new Map(
    sharingProjects.map((item) => [item.id, item.name]),
  );
  const specs = new Map(
    data?.types.map((spec) => [spec.connector_type, spec]) ?? [],
  );
  const oauthNext = `/projects/${projectId}/connections`;
  const accountUsageCounts = new Map<string, number>();
  for (const conn of data?.connections ?? []) {
    if (conn.account_id) {
      accountUsageCounts.set(conn.account_id, (accountUsageCounts.get(conn.account_id) ?? 0) + 1);
    }
  }
  const brokenConnections = (data?.connections ?? [])
    .filter(signInFixes)
    .map((item) => ({
      id: item.id,
      display_name: item.display_name,
      connector_type: item.connector_type,
    }));

  const body = () => {
    if (error)
      return (
        <div role="alert" className="space-y-2 p-6 text-sm">
          <p>{error}</p>
          <Button size="sm" variant="outline" onClick={reload}>
            {defineSourceText("Try again")}
          </Button>
        </div>
      );
    if (!data)
      return (
        <div
          role="status"
          aria-label={defineSourceText("Loading connections")}
          className="space-y-3 p-6"
        >
          {[0, 1, 2].map((key) => (
            <Skeleton key={key} className="h-20 rounded-xl" />
          ))}
        </div>
      );
    if (view.kind === "account") {
      const account = data.accounts.find((item) => item.id === view.accountId);
      if (account)
        return (
          <AccountDetailView
            key={account.id}
            account={account}
            spec={specs.get(account.connector_type)}
            data={data}
            projectId={projectId}
            projects={sharingProjects}
            projectNames={projectNames}
            requestedAction={view.allow}
            syncs={syncs}
            onBack={() => setView({ kind: "syncs" })}
            onChanged={reload}
            onBringIn={() =>
              setSetup({
                connectorType: account.connector_type,
                accountId: account.id,
              })
            }
            onOpenSource={(source) =>
              setView({
                kind: "source",
                sourceId: source.id,
                from: "account",
              })
            }
          />
        );
    }
    if (view.kind === "source") {
      const source = data.connections.find((item) => item.id === view.sourceId);
      if (source)
        return (
          <SourceDetailView
            key={source.id}
            source={source}
            spec={specs.get(source.connector_type)}
            data={data}
            projectId={projectId}
            projectNames={projectNames}
            onBack={() =>
              setView(
                view.from === "account" && source.account_id
                  ? {
                      kind: "account",
                      accountId: source.account_id,
                    }
                  : { kind: "syncs" },
              )
            }
            onChanged={reload}
            sync={syncs[source.id]}
            onSignInDetails={() => setEditing(source)}
            onFinishSetup={() => setFinishing(source)}
            onOpenAccount={(accountId) =>
              setView({
                kind: "account",
                accountId,
              })
            }
            onConnectNew={() =>
              setSetup({
                connectorType: source.connector_type,
                loginHint: previousLogin(data.accounts, source),
              })
            }
            onAskTeammate={() => setAsking([source.id])}
          />
        );
    }
    return (
      <div className="mx-auto w-full max-w-6xl min-w-0 space-y-5 p-4 sm:p-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-[min(18rem,100%)] flex-1">
            <h1 className="text-2xl font-semibold">
              {defineSourceText("Connections")}
            </h1>
            <p className="text-sm text-muted-foreground">
              {defineSourceText(
                "Bring your team's tools into this project. Each connection shows its provider account, Lodge owner, and sync schedule.",
              )}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => setSetup({ connectorType: null })}>
              <IconPlus className="size-4" />
              {defineSourceText("Connect")}
            </Button>
            {!requests.error && requests.data?.can_ask && (
              <Button size="sm" variant="outline" onClick={() => setAsking([])}>
                {defineSourceText("Ask a teammate to sign in")}
              </Button>
            )}
          </div>
        </div>
        {requests.error && (
          <div role="alert" className="flex flex-wrap items-start gap-2 text-sm">
            <Disclosure
              summary={
                <>
                  {defineSourceText("Sign-in requests")}{" "}
                  <span className="text-destructive">{defineSourceText("Unavailable")}</span>
                </>
              }
            >
              {requests.error}
            </Disclosure>
            <Button size="sm" variant="outline" onClick={requests.reload}>
              {defineSourceText("Try again")}
            </Button>
          </div>
        )}
        {!requests.error && requests.data && (
          <LoginRequestsPanel
            requests={requests.data}
            specs={specs}
            projectId={projectId}
            oauthNext={oauthNext}
            onAnswered={(movedSources) => {
              if (movedSources) reload();
              requests.reload();
            }}
            onConnectType={(connectorType) =>
              setSetup({ connectorType })
            }
          />
        )}
        <SyncInventoryView
          data={data}
          projectId={projectId}
          projectNames={projectNames}
          syncs={syncs}
          onConnect={() => setSetup({ connectorType: null })}
          onOpenAccount={(accountId) =>
            setView({ kind: "account", accountId })
          }
          onOpenSource={(source) =>
            setView({ kind: "source", sourceId: source.id, from: "syncs" })
          }
        />
        {data.shareHints.length > 0 && (
          <Disclosure
            summary={
              data.shareHints.length === 1
                ? defineSourceText("1 tool connected by a teammate isn't shared here")
                : defineSourceText("{value0} tools connected by teammates aren't shared here", {
                    value0: data.shareHints.length,
                  })
            }
          >
            <ul className="divide-y overflow-hidden rounded-lg border bg-background">
              {data.shareHints.map((hint) => {
                const name = data.typeNames[hint.connector_type] ?? hint.connector_type;
                return (
                  <li
                    key={`${hint.connector_type}:${hint.owner_name}`}
                    className="flex flex-wrap items-center gap-3 px-3 py-2.5 text-sm"
                  >
                    <ConnectorLogo connectorType={hint.connector_type} size={20} />
                    <div className="min-w-0 flex-1">
                      <span className="font-medium">{name}</span>
                      <p className="text-xs text-muted-foreground">
                        {defineSourceText(
                          "Ask {value0} to share it with this project, or connect your own.",
                          { value0: hint.owner_name },
                        )}
                      </p>
                    </div>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setSetup({ connectorType: hint.connector_type })}
                    >
                      {defineSourceText("Connect your own")}
                    </Button>
                  </li>
                );
              })}
            </ul>
          </Disclosure>
        )}
      </div>
    );
  };

  return (
    <div className="flex h-full min-w-0 flex-col overflow-y-auto">
      {body()}
      {setup && (
        <AddConnectorDialog
          projects={[
            {
              id: projectId,
              name: project?.name ?? defineSourceText("This project"),
            },
          ]}
          initialProjectId={projectId}
          initialConnectorType={setup.connectorType}
          initialAccountId={setup.accountId}
          useApiKey={setup.useApiKey}
          loginHint={setup.loginHint}
          accountUsageCounts={accountUsageCounts}
          brokenConnections={brokenConnections}
          onRebound={reload}
          lockProjectId
          mode="project"
          oauthNext={oauthNext}
          onClose={() => {
            setSetup(null);
            reload();
          }}
          onCreated={(connector) => {
            setSetup(null);
            reload();
            setView({ kind: "source", sourceId: connector.id, from: "syncs" });
          }}
        />
      )}
      {editing && (
        <ConnectionCredentialsDialog
          connectorId={editing.id}
          name={editing.display_name}
          spec={specs.get(editing.connector_type)}
          onClose={() => setEditing(null)}
          onSaved={reload}
          onManageAccounts={() => {
            setEditing(null);
            if (editing.account_id)
              setView({
                kind: "account",
                accountId: editing.account_id,
              });
          }}
        />
      )}
      {asking && data && (
        <AskTeammateDialog
          projectId={projectId}
          data={data}
          specs={specs}
          initialSelected={asking}
          onClose={() => setAsking(null)}
          onSent={(message) => {
            toast.success(message);
            requests.reload();
          }}
        />
      )}
      {mismatch && data && (
        <LoginMismatchDialog
          mismatch={mismatch}
          provider={data.typeNames[mismatch.connectorType] ?? mismatch.connectorType}
          projectId={projectId}
          connections={readersOf(data, mismatch)}
          onClose={() => setMismatch(null)}
          onSwitched={reload}
        />
      )}
      {finishing && (
        <FinishSetupDialog
          connectorId={finishing.id}
          name={finishing.display_name}
          onClose={() => setFinishing(null)}
        />
      )}
    </div>
  );
}
