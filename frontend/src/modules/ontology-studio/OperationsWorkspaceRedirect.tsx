import { Navigate, useLocation, useParams } from "react-router-dom";

/**
 * `/projects/:id/operations-workspaces/:wsId` -> the equivalent Studio route.
 *
 * The Operations workspace was retired into Ontology Studio, and the
 * migration copied every row preserving its id, so the workspace id in an old
 * link still resolves. Every bookmark, notification link, and stored asset
 * locator written before the merge keeps working; without this they would all
 * 404 on a workspace that does exist.
 *
 * Keeps old Operations links on the Operate-mode object list.
 */
export function OperationsWorkspaceRedirect() {
  const { projectId, workspaceId } = useParams();
  const { search } = useLocation();

  if (!projectId || !workspaceId) return <Navigate to="/" replace />;

  const params = new URLSearchParams(search);
  if (!params.get("section")) params.set("section", "runtime");
  return (
    <Navigate
      to={`/projects/${projectId}/ontology-studio/${workspaceId}?${params.toString()}`}
      replace
    />
  );
}
