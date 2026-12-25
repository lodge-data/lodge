import { apiFetch } from "@/api/client";

export interface CleanupJob {
  id: string;
  project_id: string;
  table_id: string;
  kind: "storage_cleanup";
  status: string;
  phase: string;
  completed: number;
  total: number | null;
  cancel_requested: boolean;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export const cleanupTerminal = (status: string) =>
  ["succeeded", "failed", "cancelled"].includes(status);
const path = (projectId: string, id = "") =>
  `/tables/cleanup-jobs${id ? `/${id}` : ""}?project_id=${encodeURIComponent(projectId)}`;

export const cleanupJobs = {
  list: (projectId: string, offset: number, signal?: AbortSignal) =>
    apiFetch<{ jobs: CleanupJob[]; total: number }>(
      `${path(projectId)}&offset=${offset}&limit=25`,
      { signal },
    ),
  read: (projectId: string, id: string, signal?: AbortSignal) =>
    apiFetch<CleanupJob>(path(projectId, id), { signal }),
  command: (projectId: string, id: string, command: "cancel" | "retry") =>
    apiFetch<CleanupJob>(path(projectId, `${id}/${command}`), {
      method: "POST",
    }),
};
