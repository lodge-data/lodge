import { useEffect } from "react";
import { useLocation } from "react-router-dom";

type View = "canvas" | "history" | "code" | "tests";

/** Apply a run link only to the pipeline tab named by that link. */
export function useWorkflowRunDeepLink(
  definitionId: string | null,
  setView: (view: View) => void,
  setRunId: (id: string | null) => void,
) {
  const { search } = useLocation();
  useEffect(() => {
    const params = new URLSearchParams(search);
    const runId = params.get("run_id");
    if (
      !runId ||
      !definitionId ||
      params.get("run_pipeline_id") !== definitionId
    )
      return;
    setRunId(runId);
    setView("history");
  }, [definitionId, search, setRunId, setView]);
}
