import { useEffect, useState } from "react";

import { branchApi } from "@/modules/branches/api";
import { fetchProjectWorkspace } from "@/modules/workspace/api";
import { newWork, type BuildResult } from "./model";

const POLL_MS = 5_000;

export async function listWork(projectId: string, canReadBranches: boolean, signal?: AbortSignal) {
  const [workspace, branches] = await Promise.all([
    fetchProjectWorkspace(projectId, {
      kind: ["app_workspace"],
      sort: "created_at",
      direction: "desc",
      limit: 100,
      include_facets: false,
      include_tag_facets: false,
      include_total: false,
      signal,
    }),
    canReadBranches ? branchApi.list(projectId, false, signal) : Promise.resolve([]),
  ]);
  return { apps: workspace.assets, branches };
}

/** Apps and test versions made since the person asked, checked while the page
 * is visible. A failed check keeps the last answer and tries again. */
export function useNewWork(
  projectId: string,
  known: readonly string[],
  userId: string,
  canReadBranches: boolean,
  live: boolean,
): BuildResult {
  const [result, setResult] = useState<BuildResult>({ app: null, version: null });
  useEffect(() => {
    if (!live) {
      setResult({ app: null, version: null });
      return;
    }
    const controller = new AbortController();
    const check = () => {
      if (document.hidden) return;
      listWork(projectId, canReadBranches, controller.signal)
        .then(({ apps, branches }) => {
          if (!controller.signal.aborted) setResult(newWork(known, apps, branches, userId));
        })
        .catch(() => undefined);
    };
    check();
    const timer = window.setInterval(check, POLL_MS);
    document.addEventListener("visibilitychange", check);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [projectId, known, userId, canReadBranches, live]);
  return result;
}
