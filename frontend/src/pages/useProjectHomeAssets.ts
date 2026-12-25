import { useEffect, useState } from "react";

import {
  fetchProjectWorkspace,
  type AssetDescriptor,
  type AssetKind,
} from "@/modules/workspace/api";

const WORKSPACE_KINDS: AssetKind[] = [
  "app_workspace",
  "network_workspace",
  "ontology_workspace",
  "spreadsheet_workspace",
  "document_workspace",
  "transform",
  "workflow_automation",
  "published_dataset",
  "model",
];

type HomeAssetsResult = {
  projectId: string;
  attempt: number;
} & ({ status: "ready"; assets: AssetDescriptor[] } | { status: "error" });

export function useProjectHomeAssets(projectId: string | null | undefined) {
  const [result, setResult] = useState<HomeAssetsResult | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    fetchProjectWorkspace(projectId, {
      kind: WORKSPACE_KINDS,
      sort: "updated_at",
      direction: "desc",
      limit: 40,
      include_facets: false,
      include_tag_facets: false,
      include_total: false,
      signal: controller.signal,
    })
      .then((response) => {
        if (!controller.signal.aborted) {
          setResult({
            projectId,
            attempt,
            status: "ready",
            assets: response.assets,
          });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setResult({ projectId, attempt, status: "error" });
        }
      });
    return () => controller.abort();
  }, [projectId, attempt]);

  const current =
    result && result.projectId === projectId && result.attempt === attempt
      ? result
      : null;
  return {
    assets: current?.status === "ready" ? current.assets : null,
    failed: current?.status === "error",
    retry: () => setAttempt((value) => value + 1),
  };
}
