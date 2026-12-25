import type { WritebackReview } from "./writeback-review/types";

export interface AppWorkspaceRead {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  source_files: Record<string, string>;
  source_directories: string[];
  dependencies: Record<string, string>;
  revision: number;
  created_at?: string;
  updated_at?: string;
  /** The write-back review as plain lines, one per source edits won't reach. */
  writeback_warnings?: string[];
  /** Per source, the fields this app edits and whether edits reach it. */
  writeback_review?: WritebackReview | null;
  /** Assets the source names that sit in the caller's own My files. */
  private_dependencies?: AppPrivateDependency[];
}

export interface AppPrivateDependency {
  asset_kind: string;
  asset_id: string;
  name: string | null;
}

export interface AppIdeSession {
  id: string;
  launch_url: string;
  expires_at: string;
  workspace_revision: number;
}

export interface AppIdeSessionStatus {
  id: string;
  status: string;
  sync_status: string;
  expires_at: string;
  workspace_revision: number;
  ready: boolean;
}

export type AppWorkbenchView = "code" | "preview";

export interface AppCompileResult {
  javascript: string;
  css: string;
  warnings: string[];
}

export type AppBuildState =
  | { status: "idle" }
  | { status: "building" }
  | { status: "ready"; result: AppCompileResult }
  | { status: "error"; message: string };
