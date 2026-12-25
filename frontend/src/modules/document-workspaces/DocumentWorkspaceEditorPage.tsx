import { useParams } from "react-router-dom";

import { DocumentWorkspaceWorkbench } from "./DocumentWorkspaceWorkbench";

export function DocumentWorkspaceEditorPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  return workspaceId ? (
    <DocumentWorkspaceWorkbench
      key={workspaceId}
      workspaceId={workspaceId}
      showLocations
    />
  ) : null;
}
