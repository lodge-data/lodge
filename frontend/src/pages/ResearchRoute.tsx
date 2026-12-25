import { Navigate, useLocation, useParams } from "react-router-dom";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { EntitlementGate } from "@/components/layout/EntitlementGate";
import { ResearchView } from "@/appRouteComponents";

/** Apps open as a project tab; members who may use an app but not the agent
 * workspace (no `agent.use`) get the app's own page instead of a denial. */
export function ResearchRoute() {
  const { projectId } = useParams();
  const location = useLocation();
  const query = new URLSearchParams(location.search);
  const appId =
    query.get("workspace_kind") === "app" ? query.get("workspace_id") : null;
  const entitlements = useProjectEntitlements(appId ? projectId : null);
  if (!appId || !projectId) return <ResearchView />;
  return (
    <EntitlementGate entitlements={entitlements}>
      {entitlements.has("agent.use") ? (
        <ResearchView />
      ) : (
        <Navigate
          replace
          to={`/projects/${projectId}/apps/${encodeURIComponent(appId)}/run${location.hash}`}
        />
      )}
    </EntitlementGate>
  );
}
