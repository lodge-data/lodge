import {
  RESOURCE_PICKERS,
  chosenIds,
  chosenItems,
  type ItemKind,
  type ResourcePicker,
} from "@/modules/admin/connectors/connectorSetup/resourcePickers";
import type { ConnectorFieldSchema, ConnectorTypeSpec } from "@/api/types";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import {
  presentStartCondition,
  startConditionKind,
} from "@/modules/pipelines/startConditions/startConditionCopy";
import type { ItemPath } from "@/modules/admin/connectors/connectorSetup/useLoginPaths";
import type { ProjectConnection } from "../useProjectConnections";
import { isSet } from "./settingWords";
import type { ConnectionSyncSchedule, SyncPipeline } from "../useSyncSchedules";

/** The items a source was told to read, and the names to show for them. */
export interface ChosenResources {
  picker: ResourcePicker | undefined;
  items: string[];
  /** Files picked, or the files a Drive source is narrowed to one by one. */
  files: string[];
  /** Names by id. The source's own labels win over its login's, which can be
   *  older, and the names its last sync read win over both. */
  labels: Record<string, string>;
  /** The login's settings under the source's own: where an item's site or
   *  workspace is saved, for building its link. */
  config: Record<string, unknown>;
}

export function chosenResources(
  source: ProjectConnection,
  account: ConnectedAccount | undefined,
): ChosenResources {
  const picker = RESOURCE_PICKERS[source.connector_type];
  const config = (source.config_json ?? {}) as Record<string, unknown>;
  const files = [
    ...(picker?.fileField ? chosenIds(config, picker.fileField) : []),
    ...(source.reads_only_file_ids ?? []),
  ];
  const items = picker ? chosenItems(picker, config) : [];
  // A whole shared drive is what it reads only when nothing inside it is named.
  const location =
    picker?.legacyGroupField && items.length === 0 && files.length === 0
      ? chosenIds(config, picker.legacyGroupField)
      : [];
  return {
    picker,
    items: [...items, ...location],
    files,
    labels: {
      ...((account?.resource_config.resource_labels as Record<string, string> | undefined) ?? {}),
      ...((config.resource_labels as Record<string, string> | undefined) ?? {}),
      ...(source.last_sync_summary?.chosen_names ?? {}),
    },
    config: { ...(account?.resource_config ?? {}), ...config },
  };
}

/** What a connection reads: its chosen items by name, or everything it can see. */
export interface ReadScope {
  /** Nothing narrows it: everything the login (or source) can reach. */
  everything: boolean;
  /** The provider lets people choose items (folders, channels, projects…). */
  pickable: boolean;
  /** What it reads, in the order shown, with each one's known name if any
   *  and where it opens in the provider's app when that follows from its id. */
  items: { id: string; name: string | null; kind: ItemKind; url: string | null }[];
  /** For a type with no picker, the settings that choose what it reads
   *  (entities, streams, feeds…), each with its schema field. */
  settings: { key: string; value: unknown; field: ConnectorFieldSchema | undefined }[];
}

export function readScope(
  source: ProjectConnection,
  account: ConnectedAccount | undefined,
  spec?: Pick<ConnectorTypeSpec, "scope_fields" | "config_schema">,
): ReadScope {
  const { picker, items, files, labels, config } = chosenResources(source, account);
  if (!picker) {
    const settings = (spec?.scope_fields ?? [])
      .filter((key) => isSet(config[key]))
      .map((key) => ({ key, value: config[key], field: spec?.config_schema.properties?.[key] }));
    return { everything: settings.length === 0, pickable: false, items: [], settings };
  }
  const itemKind: ItemKind = picker.folders ? "folder" : "item";
  const read: { id: string; kind: ItemKind }[] = [
    ...items.map((id) => ({ id, kind: itemKind })),
    ...files.map((id) => ({ id, kind: "file" as const })),
  ];
  return {
    everything: read.length === 0,
    pickable: true,
    items: read.map((item) => ({
      ...item,
      name: labels[item.id] ?? null,
      url: picker.link?.(item.id, config, item.kind) ?? null,
    })),
    settings: [],
  };
}

/** One line per pipeline: its name and how it starts, in plain words. */
export interface ScheduleLine {
  pipelineId: string;
  pipelineName: string;
  /** "Every hour", "Every weekday at 6:00 AM", "When Drive gets new data"… */
  starts: string[];
  paused: boolean;
}

export function scheduleLines(
  pipelines: SyncPipeline[],
  connectorsById: ReadonlyMap<string, { display_name: string }>,
): ScheduleLine[] {
  return pipelines.map((pipeline) => {
    const active = pipeline.starts
      .map((start) => presentStartCondition(start, connectorsById, pipeline.triggers_enabled))
      .filter((shown) => shown.state !== "off");
    // Any pipeline can be run by hand, so say so only when nothing else starts it.
    const automatic = active.filter((shown) => shown.kind !== "manual");
    return {
      pipelineId: pipeline.id,
      pipelineName: pipeline.name,
      starts: (automatic.length > 0 ? automatic : active).map((shown) => shown.description),
      paused: !pipeline.triggers_enabled && active.some((shown) => shown.kind !== "manual"),
    };
  });
}

/** When data next comes in, from every pipeline that syncs the connection. */
export type NextSync =
  | { kind: "at"; at: string }
  | { kind: "on_new_data" }
  | { kind: "scheduled" }
  | { kind: "paused" }
  | { kind: "manual" }
  | { kind: "never" };

export function nextSync(pipelines: SyncPipeline[]): NextSync {
  if (pipelines.length === 0) return { kind: "never" };
  const live = pipelines.filter((pipeline) => pipeline.triggers_enabled);
  const liveStarts = live.flatMap((pipeline) => pipeline.starts.filter((start) => start.enabled));
  const times = liveStarts
    .map((start) => start.next_fire_at)
    .filter((value): value is string => Boolean(value))
    .sort();
  if (times.length > 0) return { kind: "at", at: times[0] };
  const kinds = new Set(liveStarts.map(startConditionKind));
  if (kinds.has("new_data")) return { kind: "on_new_data" };
  // A schedule whose next time the scheduler has not worked out yet.
  if (kinds.has("schedule")) return { kind: "scheduled" };
  const paused = pipelines
    .flatMap((pipeline) => pipeline.starts)
    .some((start) => start.enabled && startConditionKind(start) !== "manual");
  return paused ? { kind: "paused" } : { kind: "manual" };
}

/**
 * The connections that sign in the same way, together: one login and every
 * connection that reads through it, or, for connections that each hold their
 * own key, every one of a provider.
 */
export interface LoginGroup {
  key: string;
  connectorType: string;
  /** Unset for connections that hold their own key, or a login the viewer
   *  cannot see (accountId says which). */
  account: ConnectedAccount | undefined;
  accountId: string | null;
  /** Connections a pipeline syncs, or every one when pipelines are hidden. */
  synced: ProjectConnection[];
  /** Connections no pipeline syncs: nothing comes in through them. */
  idle: ProjectConnection[];
}

export function groupByLogin(
  connections: ProjectConnection[],
  {
    accounts,
    schedules,
    canSeePipelines,
    providerName,
  }: {
    accounts: ReadonlyMap<string, ConnectedAccount>;
    schedules: ReadonlyMap<string, ConnectionSyncSchedule>;
    canSeePipelines: boolean;
    providerName: (connectorType: string) => string;
  },
): LoginGroup[] {
  const groups = new Map<string, LoginGroup>();
  const byName = (a: ProjectConnection, b: ProjectConnection) =>
    a.display_name.localeCompare(b.display_name);
  for (const connection of [...connections].sort(byName)) {
    const key = connection.account_id
      ? `login:${connection.account_id}`
      : `own:${connection.connector_type}`;
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        connectorType: connection.connector_type,
        account: connection.account_id ? accounts.get(connection.account_id) : undefined,
        accountId: connection.account_id,
        synced: [],
        idle: [],
      };
      groups.set(key, group);
    }
    const synced = !canSeePipelines || (schedules.get(connection.id)?.pipelines.length ?? 0) > 0;
    (synced ? group.synced : group.idle).push(connection);
  }
  return [...groups.values()].sort(
    (a, b) =>
      providerName(a.connectorType).localeCompare(providerName(b.connectorType)) ||
      (a.account?.display_name ?? "").localeCompare(b.account?.display_name ?? ""),
  );
}

/** The leading path every found item shares, when there are two or more. */
export function sharedPlace(paths: (ItemPath | undefined)[]): string[] {
  if (paths.length < 2) return [];
  const lists = paths.map((path) => (path?.found ? (path.path ?? []) : null));
  if (lists.some((list) => list === null)) return [];
  const [first, ...rest] = lists as string[][];
  let length = 0;
  while (length < first.length && rest.every((list) => list[length] === first[length])) length++;
  return first.slice(0, length);
}
