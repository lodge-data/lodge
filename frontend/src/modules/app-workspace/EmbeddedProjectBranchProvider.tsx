import { useMemo, type ReactNode } from "react";

import {
  ProjectBranchContext,
  type ProjectBranchContextValue,
} from "@/modules/branches/ProjectBranchContext";
import { defineSourceText } from "@/lib/i18n";

/**
 * App network frames are scoped to the host project's Main environment.
 *
 * The frame protocol does not carry a branch checkout, but spatial panes still
 * consume the branch context to resolve comparison state. Supplying the exact
 * Main value keeps those reads honest without starting branch API requests
 * that the sandboxed frame is not allowed to make.
 */
export function EmbeddedProjectBranchProvider({
  projectId,
  children,
}: {
  projectId: string;
  children: ReactNode;
}) {
  const value = useMemo<ProjectBranchContextValue>(() => {
    const unavailable = async () => {
      throw new Error(
        defineSourceText("Branch checkout is unavailable inside an embedded network pane."),
      );
    };
    return {
      projectId,
      canManage: false,
      environments: [],
      activeEnvironment: null,
      isBranch: false,
      loading: false,
      enterBranch: unavailable,
      exitBranch: async () => undefined,
      createBranch: unavailable,
      viewBranch: () => undefined,
      refreshEnvironments: async () => [],
    };
  }, [projectId]);

  return (
    <ProjectBranchContext.Provider value={value}>
      {children}
    </ProjectBranchContext.Provider>
  );
}
