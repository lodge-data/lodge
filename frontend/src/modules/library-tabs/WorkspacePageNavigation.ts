import { createContext, useContext } from "react";
import { useNavigate } from "react-router-dom";

/** Workspace contents open asset profiles in the surrounding peer tab strip. */
export const WorkspacePageNavigation = createContext<
  ((href: string) => void) | null
>(null);

export function useWorkspacePageNavigation() {
  const openPage = useContext(WorkspacePageNavigation);
  const navigate = useNavigate();
  return openPage ?? navigate;
}
