import { useCallback, useEffect, useRef, useState } from "react";
import { apiContextScope } from "@/api/readScope";
import { defineSourceText } from "@/lib/i18n";
import { fetchOntologyWorkspace, type OntologyWorkspaceRead } from "./api";

export function useOntologyStudioWorkspace(
  workspaceId: string | null,
  pushSnapshot?: (data: Record<string, unknown>) => void,
) {
  const [workspace, setWorkspace] = useState<OntologyWorkspaceRead | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const pending = useRef<AbortController | null>(null);
  const push = useRef(pushSnapshot);
  push.current = pushSnapshot;
  const load = useCallback(async () => {
    if (!workspaceId) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    const context = apiContextScope();
    setLoading(true);
    setError(null);
    try {
      const row = await fetchOntologyWorkspace(workspaceId, controller.signal);
      if (controller.signal.aborted || context !== apiContextScope()) return;
      setWorkspace(row);
      push.current?.({
        workspace_id: row.id,
        name: row.name,
        project_id: row.project_id,
      });
    } catch (cause) {
      if (controller.signal.aborted || context !== apiContextScope()) return;
      setError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Unable to load Data Map"),
      );
    } finally {
      if (!controller.signal.aborted && context === apiContextScope())
        setLoading(false);
    }
  }, [workspaceId]);
  useEffect(() => {
    void load();
    return () => pending.current?.abort();
  }, [load]);
  return { workspace, loading, error, load };
}
