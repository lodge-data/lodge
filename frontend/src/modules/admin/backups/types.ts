export interface BackupResponse {
  filename: string;
  size_bytes: number;
  created_at: string;
}

export interface BackupRunResponse {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "success" | "failure";
  filename: string | null;
  size_bytes: number | null;
  error_text: string | null;
  source: string;
}

export interface BackupSchedule {
  enabled: boolean;
  cron: string;
  retention_count: number;
  updated_at: string | null;
  updated_by: string | null;
  tenant_id: string | null;
}

export interface AssetLookupResponse {
  filename: string;
  asset_kind: string;
  asset_id: string;
  found: boolean;
  table_name: string;
}

export interface AssetRestoreResponse {
  filename: string;
  asset_kind: string;
  asset_id: string;
  restored: boolean;
}

export type CronMode = "daily" | "weekly" | "monthly" | "custom";
