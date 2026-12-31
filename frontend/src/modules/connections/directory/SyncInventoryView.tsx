import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Disclosure } from "@/components/ui/disclosure";
import { Pill } from "@/components/ui/pill";
import { Skeleton } from "@/components/ui/skeleton";
import { formatNumber, formatRelativeAge } from "@/lib/format";
import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import { RunTime } from "@/modules/library/RunHealthRow";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";
import type { ProjectConnection, ProjectConnectionsData } from "../useProjectConnections";
import {
  useSyncSchedules,
  type ConnectionSyncSchedule,
  type SyncedTable,
} from "../useSyncSchedules";
import type { ConnectionSync } from "../useConnectionSyncs";
import { LoginHeader } from "./SyncLoginHeader";
import { SourceRow } from "./SourceRow";
import { WhatItReads } from "./WhatItReads";
import { Hidden, NextSyncLabel, ScheduleCell } from "./SyncScheduleCells";
import { sourceNeedsAttention, sourceStatus } from "./sourceStatus";
import {
  groupByLogin,
  nextSync,
  type LoginGroup,
} from "./syncInventory";

// Text columns may shrink and wrap, so a long file name or schedule never
// spills into its neighbour. The two time columns keep room for a full time.
const ROW =
  "grid grid-cols-1 gap-x-4 gap-y-2 px-3 py-2.5 @[760px]:grid-cols-[minmax(0,1.1fr)_minmax(0,1.7fr)_minmax(0,1.4fr)_minmax(7.5rem,0.7fr)_minmax(7.5rem,0.7fr)]";

/**
 * Everything this project brings in, grouped by the login each connection
 * signs in with. Under each login, one row per connection: what it reads, the
 * tables it wrote, how and when it syncs, and when it last did. Connections
 * nothing syncs are folded away, since no data comes in through them: under
 * their login when it syncs something else, otherwise in one section below.
 */
export function SyncInventoryView({
  data,
  projectId,
  projectNames,
  syncs,
  onConnect,
  onOpenAccount,
  onOpenSource,
}: {
  data: ProjectConnectionsData;
  projectId: string;
  projectNames: Map<string, string>;
  /** Syncs started after a login signed in again, by connection id. */
  syncs: Record<string, ConnectionSync>;
  /** Open the guided wizard when nothing is connected yet. */
  onConnect?: () => void;
  onOpenAccount: (accountId: string) => void;
  onOpenSource: (source: ProjectConnection) => void;
}) {
  const schedules = useSyncSchedules(data.connections.length > 0 ? projectId : null);
  if (data.connections.length === 0)
    return (
      <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed p-10 text-center">
        <p className="text-base font-medium">
          {defineSourceText("Nothing is connected to this project yet.")}
        </p>
        <p className="max-w-md text-sm text-muted-foreground">
          {defineSourceText(
            "Connect your team's tools to start syncing data into this project.",
          )}
        </p>
        {onConnect && (
          <Button size="sm" onClick={onConnect}>
            {defineSourceText("Connect")}
          </Button>
        )}
      </div>
    );
  if (schedules.error)
    return (
      <div role="alert" className="space-y-2 text-sm">
        <p>{schedules.error}</p>
        <Button size="sm" variant="outline" onClick={schedules.reload}>
          {defineSourceText("Try again")}
        </Button>
      </div>
    );
  if (!schedules.data)
    return (
      <div role="status" aria-label={defineSourceText("Loading what syncs")} className="space-y-2">
        {[0, 1, 2].map((key) => (
          <Skeleton key={key} className="h-14 rounded-lg" />
        ))}
      </div>
    );
  const canSeePipelines = schedules.data.can_see_pipelines;
  const byId = new Map(schedules.data.connections.map((item) => [item.connector_id, item]));
  const connectorsById = new Map(data.connections.map((item) => [item.id, item]));
  const accountsById = new Map(data.accounts.map((item) => [item.id, item]));
  const providerName = (connectorType: string) => data.typeNames[connectorType] ?? connectorType;
  const specs = new Map(data.types.map((spec) => [spec.connector_type, spec]));
  const groups = groupByLogin(data.connections, {
    accounts: accountsById,
    schedules: byId,
    canSeePipelines,
    providerName,
  });
  const active: LoginGroup[] = [];
  const quiet: LoginGroup[] = [];
  let syncedCount = 0;
  let idleCount = 0;
  for (const group of groups) {
    (group.synced.length > 0 ? active : quiet).push(group);
    syncedCount += group.synced.length;
    idleCount += group.idle.length;
  }
  const login = (group: LoginGroup, body: ReactNode) => {
    const provider = providerName(group.connectorType);
    return (
      <li key={group.key} aria-label={provider}>
        <LoginHeader
          group={group}
          provider={provider}
          spec={specs.get(group.connectorType)}
          projectId={projectId}
          projectNames={projectNames}
          syncing={
            [...group.synced, ...group.idle].filter(
              (source) => syncs[source.id]?.phase === "running",
            ).length
          }
          onOpenAccount={onOpenAccount}
        />
        {body}
      </li>
    );
  };
  const row = (source: ProjectConnection, group: LoginGroup) => (
    <SyncRow
      key={source.id}
      source={source}
      provider={providerName(source.connector_type)}
      spec={specs.get(source.connector_type)}
      account={group.account}
      projectId={projectId}
      sync={syncs[source.id]}
      schedule={byId.get(source.id)}
      canSeePipelines={canSeePipelines}
      connectorsById={connectorsById}
      onOpen={() => onOpenSource(source)}
    />
  );
  return (
    <div className="@container min-w-0 space-y-3">
      {canSeePipelines ? (
        <SyncSummary synced={syncedCount} idle={idleCount} />
      ) : (
        <p className="text-xs text-muted-foreground">
          {defineSourceText(
            "You can't see this project's pipelines, so schedules are hidden. A project admin can show you when each source syncs.",
          )}
        </p>
      )}
      {active.length > 0 && (
        <div className="min-w-0 overflow-hidden rounded-lg border">
          <div
            aria-hidden
            className={cn(
              ROW,
              "hidden border-b bg-surface-raised py-1.5 text-label font-medium text-muted-foreground @[760px]:grid",
            )}
          >
            <span>{defineSourceText("Connection")}</span>
            <span>{defineSourceText("What it reads")}</span>
            <span>{defineSourceText("When it syncs")}</span>
            <span>{defineSourceText("Last synced")}</span>
            <span>{defineSourceText("Next sync")}</span>
          </div>
          <ul className="divide-y">
            {active.map((group) =>
              login(
                group,
                <>
                  <ul className="divide-y">{group.synced.map((source) => row(source, group))}</ul>
                  {group.idle.length > 0 && (
                    <Disclosure
                      defaultOpen
                      className="mx-3 my-2"
                      summary={
                        group.idle.length === 1
                          ? defineSourceText("1 more connection on this login, nothing syncs it")
                          : defineSourceText(
                              "{value0} more connections on this login, nothing syncs them",
                              { value0: group.idle.length },
                            )
                      }
                    >
                      <IdleConnections connections={group.idle} onOpenSource={onOpenSource} />
                    </Disclosure>
                  )}
                </>,
              ),
            )}
          </ul>
        </div>
      )}
      {quiet.length > 0 && (
        <Disclosure
          defaultOpen
          summary={
            quiet.length === 1
              ? defineSourceText("1 login connected, nothing syncs from it")
              : defineSourceText("{value0} logins connected, nothing syncs from them", {
                  value0: quiet.length,
                })
          }
        >
          <ul className="divide-y overflow-hidden rounded-md border bg-background">
            {quiet.map((group) =>
              login(
                group,
                !onlyRepeatsHeader(group, providerName(group.connectorType)) && (
                  <IdleConnections connections={group.idle} onOpenSource={onOpenSource} />
                ),
              ),
            )}
          </ul>
        </Disclosure>
      )}
    </div>
  );
}

/** One sentence up top: how much brings data in, and how much is idle. */
function SyncSummary({ synced, idle }: { synced: number; idle: number }) {
  const lead =
    synced === 0
      ? defineSourceText("Nothing syncs into this project yet.")
      : synced === 1
        ? defineSourceText("1 connection brings data into this project.")
        : defineSourceText("{value0} connections bring data into this project.", {
            value0: synced,
          });
  const rest =
    idle === 0
      ? null
      : idle === 1
        ? defineSourceText("1 more is connected, but nothing syncs it.")
        : defineSourceText("{value0} more are connected, but nothing syncs them.", {
            value0: idle,
          });
  return (
    <p className="text-sm text-muted-foreground">
      {lead}
      {rest && ` ${rest}`}
    </p>
  );
}

/** A connection named just like its login header: the provider or the login. */
function namesHeader(
  source: ProjectConnection,
  provider: string,
  account: ConnectedAccount | undefined,
): boolean {
  const name = source.display_name.trim().toLocaleLowerCase();
  const same = (text: string | undefined) => text?.trim().toLocaleLowerCase() === name;
  return same(provider) || same(account?.display_name);
}

/**
 * A login whose one connection is named just like its header, with nothing
 * wrong: listing it would only say the header again. The header opens the
 * login, whose page lists the connection.
 */
function onlyRepeatsHeader(group: LoginGroup, provider: string): boolean {
  if (!group.account || group.idle.length !== 1) return false;
  const [source] = group.idle;
  return namesHeader(source, provider, group.account) && !sourceNeedsAttention(source);
}

/** Connections nothing syncs, by name: each opens to set it up or remove it. */
function IdleConnections({
  connections,
  onOpenSource,
}: {
  connections: ProjectConnection[];
  onOpenSource: (source: ProjectConnection) => void;
}) {
  return (
    <ul className="divide-y">
      {connections.map((source) => (
        <SourceRow key={source.id} source={source} onOpen={() => onOpenSource(source)} />
      ))}
    </ul>
  );
}

function SyncRow({
  source,
  provider,
  spec,
  account,
  projectId,
  sync,
  schedule,
  canSeePipelines,
  connectorsById,
  onOpen,
}: {
  source: ProjectConnection;
  provider: string;
  spec: ConnectorTypeSpec | undefined;
  account: ConnectedAccount | undefined;
  projectId: string;
  sync: ConnectionSync | undefined;
  schedule: ConnectionSyncSchedule | undefined;
  canSeePipelines: boolean;
  connectorsById: ReadonlyMap<string, { display_name: string }>;
  onOpen: () => void;
}) {
  const pipelines = schedule?.pipelines ?? [];
  const status = sourceStatus(source, sync);
  // The login header above already shows the provider's logo and name.
  const repeatsHeader = namesHeader(source, provider, account);
  return (
    <li className={cn(ROW, "text-sm")}>
      <button
        className="min-w-0 self-start rounded text-left hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        onClick={onOpen}
        aria-label={
          repeatsHeader
            ? defineSourceText("{value0} connection settings", { value0: source.display_name })
            : undefined
        }
      >
        {repeatsHeader ? (
          <span className="block text-muted-foreground">
            {defineSourceText("Connection settings")}
          </span>
        ) : (
          <span className="block break-words font-medium">{source.display_name}</span>
        )}
        {sourceNeedsAttention(source) || source.status === "configuration_required" ? (
          <span className="mt-1 inline-block">
            <Pill tone={status.tone}>{status.label}</Pill>
          </span>
        ) : null}
      </button>
      <Cell label={defineSourceText("What it reads")}>
        <WhatItReads
          source={source}
          account={account}
          spec={spec}
          provider={provider}
          projectId={projectId}
        />
        <SyncedTables tables={schedule?.tables ?? []} projectId={projectId} />
      </Cell>
      <Cell label={defineSourceText("When it syncs")}>
        <ScheduleCell
          pipelines={pipelines}
          canSeePipelines={canSeePipelines}
          connectorsById={connectorsById}
        />
      </Cell>
      <Cell label={defineSourceText("Last synced")}>
        {source.last_sync_at ? (
          <RunTime value={source.last_sync_at} className="text-sm text-foreground" />
        ) : (
          <span className="text-muted-foreground">{defineSourceText("Not yet")}</span>
        )}
      </Cell>
      <Cell label={defineSourceText("Next sync")}>
        {canSeePipelines ? <NextSyncLabel next={nextSync(pipelines)} /> : <Hidden />}
      </Cell>
    </li>
  );
}

/** A column value with its heading shown inline when the pane is too narrow for columns. */
function Cell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0 space-y-1">
      <p className="text-xs font-medium text-muted-foreground @[760px]:hidden">{label}</p>
      {children}
    </div>
  );
}

function SyncedTables({ tables, projectId }: { tables: SyncedTable[]; projectId: string }) {
  if (tables.length === 0) return null;
  return (
    <Disclosure
      className="mt-1"
      summary={
        tables.length === 1
          ? defineSourceText("1 table brought in")
          : defineSourceText("{value0} tables brought in", { value0: tables.length })
      }
    >
      <ul className="max-h-48 space-y-1.5 overflow-y-auto px-2.5 pb-2 text-xs">
        {tables.map((table) => (
          <li key={table.id} className="min-w-0">
            <Link
              to={assetOpenPath("datatable", projectId, table.id)}
              className="break-words font-medium hover:underline"
            >
              {table.name}
            </Link>
            <span className="block text-muted-foreground">
              {defineSourceText("{value0} rows · updated {value1}", {
                value0: formatNumber(table.row_count),
                value1: formatRelativeAge(table.updated_at),
              })}
            </span>
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}
