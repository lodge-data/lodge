import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { WorkspaceKind } from "./useWorkspaceTabs";

export interface ActiveWorkEntry {
  id: string;
  kind: string;
  label: string;
  status: string;
  at: string;
  workspace_kind: WorkspaceKind | null;
  workspace_id: string | null;
  resource_id: string | null;
}

interface ActiveWorkResponse {
  items: ActiveWorkEntry[];
}

const ACTIVE_WORK_POLL_MS = 5_000;

/** The one empty list, so "nothing running" keeps a stable identity. */
export const NO_ACTIVE_WORK: ActiveWorkEntry[] = [];

function sameActiveWork(
  previous: ActiveWorkEntry[] | null,
  next: ActiveWorkEntry[],
): boolean {
  if (previous === null || previous.length !== next.length) return false;
  return previous.every((item, index) => {
    const other = next[index];
    return (
      item.id === other.id &&
      item.kind === other.kind &&
      item.label === other.label &&
      item.status === other.status &&
      item.at === other.at &&
      item.workspace_kind === other.workspace_kind &&
      item.workspace_id === other.workspace_id &&
      item.resource_id === other.resource_id
    );
  });
}

export function activeWorkMatchesTab(
  item: ActiveWorkEntry,
  workspaceKind: WorkspaceKind,
  workspaceId: string,
): boolean {
  return (
    item.workspace_kind === workspaceKind &&
    (item.workspace_id === null || item.workspace_id === workspaceId)
  );
}

export function activeWorkStatusLabel(status: string): string {
  switch (status) {
    case "pending":
    case "queued":
      return "Queued";
    case "provisioning":
      return "Starting";
    case "awaiting_approval":
    case "pending_approval":
    case "pending_output_review":
      return "Needs approval";
    case "cancelling":
      return "Stopping";
    case "paused":
      return "Paused";
    case "approved":
    case "running":
    case "executing":
      return "Running";
    default:
      return status.replaceAll("_", " ");
  }
}

export function useProjectActiveWork(projectId: string | null) {
  const [activeWork, setActiveWork] = useState<ActiveWorkEntry[] | null>(null);

  useEffect(() => {
    if (!projectId) {
      setActiveWork(NO_ACTIVE_WORK);
      return;
    }

    let live = true;
    let timer: number | null = null;
    let controller: AbortController | null = null;
    setActiveWork(null);

    const load = async () => {
      controller = new AbortController();
      try {
        const response = await apiFetch<ActiveWorkResponse>(
          `/projects/${projectId}/activity/active-work`,
          { signal: controller.signal },
        );
        // Every open workspace receives this list, so a poll that saw
        // nothing change keeps the previous array: a fresh one every
        // five seconds re-rendered all of them for no reason.
        if (live) {
          setActiveWork((previous) =>
            sameActiveWork(previous, response.items) ? previous : response.items,
          );
        }
      } catch {
        // Keep the last known state during a transient poll failure. A
        // failed status read must not make active work disappear.
      } finally {
        if (live) timer = window.setTimeout(load, ACTIVE_WORK_POLL_MS);
      }
    };

    void load();
    return () => {
      live = false;
      if (timer !== null) window.clearTimeout(timer);
      controller?.abort();
    };
  }, [projectId]);

  return activeWork;
}
