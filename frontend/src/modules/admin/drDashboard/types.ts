export interface Gate {
  name: string;
  status: "ok" | "warning" | "failed";
  value: string | null;
  message: string;
}

export interface DrReadiness {
  ready: boolean;
  checked_at: string;
  postgres_version: string | null;
  archive_destination: string | null;
  gates: Gate[];
}

export interface WalgStatus {
  installed: boolean;
  version: string | null;
  binary_path: string | null;
  archive_destination: string | null;
  error: string | null;
}

export interface WalgRun {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "queued" | "running" | "success" | "failure";
  backup_name: string | null;
  size_bytes: number | null;
  error_text: string | null;
  source: "manual" | "scheduled";
}

export interface WalgArchiveEntry {
  backup_name?: string;
  time?: string;
  wal_file_name?: string;
  [k: string]: unknown;
}

export interface WalgBaseBackups {
  runs: WalgRun[];
  archive: WalgArchiveEntry[];
}

export interface RestoreDrill {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "queued" | "running" | "success" | "failure" | "cancelled";
  target_time: string | null;
  base_backup_name: string | null;
  restored_alembic_revision: string | null;
  user_count: number | null;
  project_count: number | null;
  document_count: number | null;
  progress_phase: string | null;
  progress_message: string | null;
  progress_updated_at: string | null;
  error_text: string | null;
  source: "manual" | "scheduled";
}

export interface RestoreDrills {
  drills: RestoreDrill[];
}

export interface PitrRestoreDrillCancelResponse {
  cancelled: boolean;
  message: string;
  drill: RestoreDrill;
}

export interface ObjectStorageGate {
  name: string;
  status: "ok" | "advisory" | "failed" | "not_applicable";
  value: string | null;
  message: string;
}

export interface ObjectStorageReadiness {
  ready: boolean;
  backend_type: string;
  bucket: string | null;
  checked_at: string;
  gates: ObjectStorageGate[];
}

export interface ObjectStorageDrillFailedKey {
  key: string;
  reason: string;
}

export interface ObjectStorageRestoreDrill {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "queued" | "running" | "success" | "failure" | "cancelled";
  sample_size: number | null;
  success_count: number | null;
  failure_count: number | null;
  progress_phase: string | null;
  progress_message: string | null;
  progress_updated_at: string | null;
  failed_keys: ObjectStorageDrillFailedKey[] | null;
  error_text: string | null;
  source: "manual" | "scheduled";
}

export interface ObjectStorageRestoreDrills {
  drills: ObjectStorageRestoreDrill[];
}

export interface ObjectStorageRestoreDrillCancelResponse {
  cancelled: boolean;
  message: string;
  drill: ObjectStorageRestoreDrill;
}

export interface PitrRestoreDrillTriggerResponse {
  started: boolean;
  message: string;
  drill: RestoreDrill;
}

export interface ActionItem {
  title: LocalizedText;
  detail: LocalizedText;
  severity: "critical" | "warning" | "proof";
}
import type { LocalizedText } from "@/lib/i18n";
