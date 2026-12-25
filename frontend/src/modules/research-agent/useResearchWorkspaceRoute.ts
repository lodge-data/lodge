import { useCallback, useMemo } from "react";
import {
  createSearchParams,
  useLocation,
  useNavigate,
  useSearchParams,
  type SetURLSearchParams,
} from "react-router-dom";

import { workspaceKindFromUrl } from "./ResearchViewModel";

export function useResearchWorkspaceRoute() {
  const [searchParams] = useSearchParams();
  const { hash } = useLocation();
  const navigate = useNavigate();
  const setSearchParams = useCallback<SetURLSearchParams>(
    (next, options) => {
      const params = createSearchParams(
        typeof next === "function" ? next(searchParams) : next,
      );
      const currentConversation = searchParams.get("conversation");
      const nextConversation = params.get("conversation");
      // Router search updates discard fragments. Keep the citation while
      // opening its chat, but never carry it into a different or cleared chat.
      const keepLocator =
        nextConversation &&
        (!currentConversation || currentConversation === nextConversation);
      const agent = searchParams.get("agent");
      const workspaceLaunch = Boolean(
        searchParams.get("workspace_kind") && searchParams.get("workspace_id"),
      );
      if (
        keepLocator &&
        !params.has("agent") &&
        (agent === "closed" || (!agent && workspaceLaunch))
      ) {
        params.set("agent", "closed");
      }
      navigate(
        { search: params.toString(), hash: keepLocator ? hash : "" },
        options,
      );
    },
    [hash, navigate, searchParams],
  );
  const urlConversationId = searchParams.get("conversation");
  const urlWorkspaceKind = workspaceKindFromUrl(
    searchParams.get("workspace_kind"),
  );
  const urlWorkspaceId = searchParams.get("workspace_id");
  const urlWorkspaceData = useMemo(() => {
    if (urlWorkspaceKind !== "model_studio" || !urlWorkspaceId)
      return undefined;
    return {
      workspace_id: urlWorkspaceId,
      selected_model_id: searchParams.get("model"),
      active_section: searchParams.get("tab"),
      creating: searchParams.get("new") === "1",
    };
  }, [searchParams, urlWorkspaceId, urlWorkspaceKind]);
  return {
    searchParams,
    setSearchParams,
    urlConversationId,
    urlWorkspaceData,
    urlWorkspaceId,
    urlWorkspaceKind,
  };
}
