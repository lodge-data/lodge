import {
  Navigate,
  Outlet,
  useLocation,
  useOutletContext,
  useParams,
} from "react-router-dom";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { assetPageTab } from "@/modules/library-tabs/assetPagePaths";
import { EntitlementGate, type ProjectEntitlements } from "./EntitlementGate";

/** Direct project links enter the same workbench used by the project sidebar. */
export function ProjectLayout() {
  const { projectId } = useParams();
  const location = useLocation();
  const entitlements = useProjectEntitlements(projectId);
  const href = location.pathname + location.search + location.hash;
  const page = projectId && assetPageTab(href, projectId);
  const outlet = (
    <div className="h-full min-h-0">
      <Outlet context={entitlements} />
    </div>
  );
  if (!page) return outlet;
  const workbench = new URLSearchParams({ page: href });
  const conversation = new URLSearchParams(location.search).get("conversation");
  if (conversation) workbench.set("conversation", conversation);
  return (
    <EntitlementGate entitlements={entitlements}>
      {entitlements.has("agent.use") ? (
        <Navigate to={`/projects/${projectId}/research?${workbench}`} replace />
      ) : (
        outlet
      )}
    </EntitlementGate>
  );
}

/** The bare project link resumes the workbench as it was left, rather than
 *  naming a page, so it restores the same tabs a refresh does. Members
 *  without the agent workspace get the Library page. Renders inside
 *  ``ProjectLayout``, which supplies the project's entitlements. */
export function ProjectEntryRedirect() {
  const { projectId } = useParams();
  const { search, hash } = useLocation();
  const entitlements = useOutletContext<ProjectEntitlements>();
  return (
    <EntitlementGate entitlements={entitlements}>
      <Navigate
        replace
        to={
          entitlements.has("agent.use")
            ? `/projects/${projectId}/research${search}${hash}`
            : `workspace${search}${hash}`
        }
      />
    </EntitlementGate>
  );
}
