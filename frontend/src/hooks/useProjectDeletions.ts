import { useEffect } from "react";
import { toast } from "sonner";
import { apiFetch, ApiRequestError } from "@/api/client";

export interface ProjectDeletion {
  id: string;
  target_project_id: string;
  project_name: string;
  status: "queued" | "running" | "stalled" | "cancelling" | "succeeded" | "failed" | "cancelled";
  phase: string;
  completed: number;
  total: number;
  error_text: string | null;
  records_deleted: boolean;
}

const storageKey = (userId: string) => `lodge.projectDeletions.${userId}`;
const changed = "lodge:project-deletions";
export const PROJECT_DELETION_FINISHED = "lodge:project-deletion-finished";

function pendingIds(userId: string): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(storageKey(userId)) ?? "[]");
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

function remember(userId: string, id: string) {
  localStorage.setItem(storageKey(userId), JSON.stringify([...new Set([...pendingIds(userId), id])]));
  window.dispatchEvent(new Event(changed));
}

function forget(userId: string, id: string) {
  localStorage.setItem(storageKey(userId), JSON.stringify(pendingIds(userId).filter((value) => value !== id)));
}

export async function startProjectDeletion(projectId: string, userId: string): Promise<void> {
  const job = await apiFetch<ProjectDeletion>(`/projects/${projectId}`, { method: "DELETE" });
  remember(userId, job.id);
}

export function useProjectDeletions(userId: string | undefined, refresh: () => Promise<void>, onProjectRemoved?: (projectId: string) => void) {
  useEffect(() => {
    if (!userId) return;
    let stopped = false;
    let busy = false;
    const terminalSeen = new Set<string>();
    const removedSeen = new Set<string>();
    const update = async () => {
      if (busy) return;
      busy = true;
      try {
        for (const id of pendingIds(userId)) {
          if (terminalSeen.has(id)) continue;
          let job: ProjectDeletion;
          try {
            job = await apiFetch<ProjectDeletion>(`/projects/deletions/${id}`);
          } catch (error) {
            if (stopped) return;
            if (error instanceof ApiRequestError && [403, 404].includes(error.status)) {
              forget(userId, id);
              toast.dismiss(id);
            } else toast.error("Could not read deletion progress. Retrying…", { id, duration: Infinity });
            continue;
          }
          if (stopped) return;
          const terminal = ["succeeded", "failed", "cancelled"].includes(job.status);
          if (job.records_deleted && !removedSeen.has(id)) {
            removedSeen.add(id);
            await refresh();
            onProjectRemoved?.(job.target_project_id);
            window.dispatchEvent(new Event(PROJECT_DELETION_FINISHED));
          }
          if (terminal) {
            terminalSeen.add(id);
            if (job.status === "succeeded") {
              forget(userId, id);
              toast.success(`Deleted “${job.project_name}”`, { id, duration: 5000, action: undefined, description: undefined });
            } else toast.error(`${job.project_name}: ${job.error_text ?? job.phase}`, {
              id, duration: Infinity,
              description: job.records_deleted ? "Project removed; remaining file cleanup is paused." : "Project records were not removed.",
              action: { label: "Retry", onClick: (event) => {
                event.preventDefault();
                void apiFetch<ProjectDeletion>(`/projects/deletions/${id}/retry`, { method: "POST" })
                  .then(() => remember(userId, id))
                  .catch((error: unknown) => toast.error(error instanceof Error ? error.message : "Could not retry deletion"));
              } },
            });
            if (!job.records_deleted) {
              await refresh();
              window.dispatchEvent(new Event(PROJECT_DELETION_FINISHED));
            }
          } else {
            const count = job.total > 0 ? ` (${job.completed}/${job.total})` : "";
            toast.message(`Deleting “${job.project_name}”`, {
              id, duration: Infinity,
              description: `${job.status === "cancelling" ? "Stopping deletion" : job.status === "stalled" ? "Taking longer than expected" : job.phase}${count}. ${job.records_deleted ? "Stopping pauses remaining file cleanup." : "You can stop before project records are removed."}`,
              action: job.status === "cancelling" ? undefined : {
                label: "Stop",
                onClick: (event) => {
                event.preventDefault();
                  void apiFetch(`/projects/deletions/${id}/cancel`, { method: "POST" })
                    .then(() => update())
                    .catch((error: unknown) => toast.error(error instanceof Error ? error.message : "Could not stop deletion"));
                },
              },
            });
          }
        }
      } finally {
        busy = false;
      }
    };
    void update();
    const interval = window.setInterval(() => void update(), 2000);
    const wake = () => { terminalSeen.clear(); void update(); };
    window.addEventListener(changed, wake);
    return () => {
      stopped = true;
      window.clearInterval(interval);
      window.removeEventListener(changed, wake);
      pendingIds(userId).forEach((id) => toast.dismiss(id));
    };
  }, [userId, refresh, onProjectRemoved]);
}
