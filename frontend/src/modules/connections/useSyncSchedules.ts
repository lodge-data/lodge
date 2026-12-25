import { usePolledGet } from "@/hooks/usePolledGet";

/** One way a pipeline starts, reduced to what a description reads. */
export interface SyncStart {
  trigger_type: string;
  enabled: boolean;
  config: Record<string, unknown>;
  next_fire_at: string | null;
}

/** A pipeline that syncs a connection, as the viewer may see it. */
export interface SyncPipeline {
  id: string;
  name: string;
  triggers_enabled: boolean;
  starts: SyncStart[];
}

/** A table a sync of the connection wrote, such as one tab of a spreadsheet. */
export interface SyncedTable {
  id: string;
  name: string;
  row_count: number;
  updated_at: string;
}

export interface ConnectionSyncSchedule {
  connector_id: string;
  pipelines: SyncPipeline[];
  tables: SyncedTable[];
}

export interface ProjectSyncSchedules {
  /** False when the viewer may not read pipelines, so empty lists mean hidden. */
  can_see_pipelines: boolean;
  connections: ConnectionSyncSchedule[];
}

/** Every connection's pipelines and synced tables for the project, in one read.
 *  A null project skips the read. */
export function useSyncSchedules(projectId: string | null) {
  return usePolledGet<ProjectSyncSchedules>(
    projectId ? `/connectors/sync-schedules?project_id=${encodeURIComponent(projectId)}` : null,
    null,
  );
}
