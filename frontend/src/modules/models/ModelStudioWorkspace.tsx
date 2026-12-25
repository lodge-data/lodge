import { useEffect, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import type { WorkspaceRendererArgs } from "@/modules/research-agent/workspaceRendererTypes";
import { ModelStudio } from "./ModelStudio";
import {
  DEFAULT_MODEL_STUDIO_TAB,
  parseModelStudioTab,
  type ModelStudioTab,
} from "./modelStudioTabs";

function stringValue(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

export function ModelStudioWorkspace({
  workspaceData,
  contextRef,
  pushSnapshot,
}: WorkspaceRendererArgs) {
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const [searchParams] = useSearchParams();
  const projectId =
    stringValue(workspaceData?.workspace_id) ??
    stringValue(workspaceData?.project_id) ??
    routeProjectId ??
    null;
  const [selectedModelId, setSelectedModelId] = useState<string | null>(() =>
    stringValue(workspaceData?.selected_model_id) ?? searchParams.get("model"),
  );
  const [tab, setTab] = useState<ModelStudioTab>(
    () =>
      parseModelStudioTab(workspaceData?.active_section) ??
      parseModelStudioTab(searchParams.get("tab")) ??
      DEFAULT_MODEL_STUDIO_TAB,
  );
  const [creating, setCreating] = useState(
    () => workspaceData?.creating === true || searchParams.get("new") === "1",
  );
  const createFolderId = searchParams.get("new_folder") ?? undefined;

  useEffect(() => {
    if (!workspaceData) return;
    if (Object.hasOwn(workspaceData, "selected_model_id")) {
      setSelectedModelId(stringValue(workspaceData.selected_model_id));
    }
    const savedTab = parseModelStudioTab(workspaceData.active_section);
    if (savedTab) setTab(savedTab);
    if (typeof workspaceData.creating === "boolean") {
      setCreating(workspaceData.creating);
    }
  }, [workspaceData]);

  useEffect(() => {
    if (!projectId || !pushSnapshot) return;
    pushSnapshot({
      workspace_id: projectId,
      selected_model_id: selectedModelId,
      active_section: tab,
      creating,
    });
  }, [creating, projectId, pushSnapshot, selectedModelId, tab]);

  useEffect(() => {
    if (!contextRef || !projectId) return;
    contextRef.current = () => ({
      workspace_id: projectId,
      project_id: projectId,
      selected_model_id: selectedModelId,
      active_section: tab,
      creating,
    });
    return () => {
      contextRef.current = null;
    };
  }, [contextRef, creating, projectId, selectedModelId, tab]);

  if (!projectId) return null;

  return (
    <ModelStudio
      projectId={projectId}
      selectedModelId={selectedModelId}
      creating={creating}
      createFolderId={createFolderId}
      onStartCreate={() => {
        setSelectedModelId(null);
        setCreating(true);
      }}
      onCancelCreate={() => setCreating(false)}
      onSelectModel={(modelId) => {
        setCreating(false);
        if (modelId !== selectedModelId) setTab(DEFAULT_MODEL_STUDIO_TAB);
        setSelectedModelId(modelId);
      }}
      tab={tab}
      onTabChange={setTab}
    />
  );
}
