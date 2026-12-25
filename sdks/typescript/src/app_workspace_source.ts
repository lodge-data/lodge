/** An App Workspace's complete source tree, as `getAppWorkspace` returns it for an external build. */
export interface AppWorkspaceSource {
  id: string;
  project_id: string;
  project_branch_id: string | null;
  name: string;
  description: string | null;
  source_files: Record<string, string>;
  source_directories: string[];
  dependencies: Record<string, string>;
  revision: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}
