import { useCallback } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";

export function useOpenProjectStudio(projectId: string | undefined) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { pathname } = useLocation();
  return useCallback(
    (type?: string) => {
      if (!projectId) return;
      const query = new URLSearchParams({ agent: "closed" });
      if (params.get("new") === "1" && !params.get("conversation"))
        query.set("new", "1");
      if (type) {
        query.set("section", "schema");
        query.set("tab", "entity-types");
        query.set("entity_type", type);
      }
      const conversation =
        pathname === `/projects/${projectId}/research`
          ? params.get("conversation")
          : null;
      if (conversation) query.set("conversation", conversation);
      const href = `${getWorkspaceOpenPath("ontology", projectId, projectId)}&${query}`;
      if (pathname === `/projects/${projectId}/research` && conversation) {
        const next = new URLSearchParams(params);
        next.set("page", href);
        navigate({ search: next.toString() });
      } else navigate(href);
    },
    [projectId, navigate, params, pathname],
  );
}
