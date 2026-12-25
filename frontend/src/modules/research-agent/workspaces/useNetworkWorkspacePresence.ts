import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";

export interface NetworkWorkspaceViewer {
  user_id: string;
  display_name: string;
  avatar_url: string | null;
  last_seen_at: string;
}

const PRESENCE_INTERVAL_MS = 15_000;
const MAX_VIEWERS = 50;

export function networkWorkspacePresencePath(workspaceId: string): string {
  return `/assets/network_workspace/${workspaceId}/presence`;
}

export function boundNetworkWorkspaceViewers(
  viewers: readonly NetworkWorkspaceViewer[],
): NetworkWorkspaceViewer[] {
  return viewers.slice(0, MAX_VIEWERS);
}

/** Bounded collaborator awareness backed by Lodge's shared asset-presence service. */
export function useNetworkWorkspacePresence(workspaceId: string) {
  const [viewers, setViewers] = useState<NetworkWorkspaceViewer[]>([]);

  useEffect(() => {
    let active = true;
    const path = networkWorkspacePresencePath(workspaceId);
    const refresh = async () => {
      try {
        const response = await apiFetch<{ viewers: NetworkWorkspaceViewer[] }>(path);
        if (active) setViewers(boundNetworkWorkspaceViewers(response.viewers));
      } catch {
        // Presence is advisory. A transient Redis/API failure must not wedge the map.
        if (active) setViewers([]);
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), PRESENCE_INTERVAL_MS);
    return () => {
      active = false;
      window.clearInterval(timer);
      void apiFetch<void>(path, { method: "DELETE" }).catch(() => undefined);
    };
  }, [workspaceId]);

  return viewers;
}
