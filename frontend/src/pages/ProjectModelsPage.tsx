import { Navigate, useParams, useSearchParams } from "react-router-dom";
import { parseModelStudioTab } from "@/modules/models/modelStudioTabs";
import { modelWorkspaceUrl } from "@/modules/models/modelWorkspaceUrl";

export function ProjectModelsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const [searchParams] = useSearchParams();
  if (!projectId) return null;
  const selectedModelId = searchParams.get("model");
  return (
    <Navigate
      replace
      to={modelWorkspaceUrl(projectId, {
        modelId: selectedModelId,
        creating: searchParams.get("new") === "1",
        tab: parseModelStudioTab(searchParams.get("tab")),
      })}
    />
  );
}
