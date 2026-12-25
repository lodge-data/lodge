import { useCallback } from "react";

import { apiFetch } from "@/api/client";
import {
  type OperationalMapTopic,
  useOperationalMapLive,
} from "@/modules/network-analysis/geo/useOperationalMapLive";
import type { NetworkWorkspaceRow } from "./NetworkWorkspace-snapshot";

/** Refresh a saved network workspace after another client changes its view state. */
export function useNetworkWorkspaceRealtime({
  projectId,
  workspaceId,
  onSnapshot,
  isOwnSavedSettings,
}: {
  projectId: string | null | undefined;
  workspaceId: string | null;
  onSnapshot: (snapshot: Record<string, unknown>) => void;
  /** True for settings this client saved itself: nothing new to apply. */
  isOwnSavedSettings: (settings: Record<string, unknown>) => boolean;
}) {
  const refresh = useCallback(
    (topics: ReadonlySet<OperationalMapTopic>) => {
      if (!topics.has("workspace") || !workspaceId) return;
      void apiFetch<NetworkWorkspaceRow>(`/network/workspaces/${workspaceId}`)
        .then((workspace) => {
          if (!workspace.settings_json) return;
          if (isOwnSavedSettings(workspace.settings_json)) return;
          onSnapshot({ ...workspace.settings_json, workspace_id: workspaceId });
        })
        .catch(() => undefined);
    },
    [isOwnSavedSettings, onSnapshot, workspaceId],
  );

  useOperationalMapLive({
    projectId: projectId ?? "",
    enabled: Boolean(projectId && workspaceId),
    onInvalidation: refresh,
    cursorScope: workspaceId ?? "workspace",
  });
}
