import { useCallback, useState } from "react";

import {
  VIEW_MODE_STORAGE_KEY,
  readViewMode,
} from "@/modules/workspace/projectWorkspaceState";
import type { WorkspaceViewMode } from "@/modules/workspace/ViewModeToggle";

export function useWorkspaceViewMode() {
  const [viewMode, setViewModeState] = useState<WorkspaceViewMode>(() =>
    readViewMode(),
  );
  const setViewMode = useCallback((next: WorkspaceViewMode) => {
    setViewModeState(next);
    try {
      window.localStorage.setItem(VIEW_MODE_STORAGE_KEY, next);
    } catch {
      // View mode is a convenience preference; private mode or quota
      // failures should not block the workspace.
    }
  }, []);
  return [viewMode, setViewMode] as const;
}
