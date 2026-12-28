import { createContext, useContext } from "react";

import type { ProjectBranch } from "./api";
import { defineSourceText } from "@/lib/i18n";


export interface ProjectBranchContextValue {
  projectId: string | null;
  canManage: boolean;
  environments: ProjectBranch[];
  activeEnvironment: ProjectBranch | null;
  isBranch: boolean;
  loading: boolean;
  enterBranch: (environmentId?: string) => Promise<ProjectBranch>;
  exitBranch: () => Promise<void>;
  createBranch: (name: string) => Promise<ProjectBranch>;
  /** Show another version, or Main for null, while this tab views as someone. */
  viewBranch: (environmentId: string | null) => void;
  refreshEnvironments: () => Promise<ProjectBranch[]>;
}

export const ProjectBranchContext =
  createContext<ProjectBranchContextValue | null>(null);

export function useOptionalProjectBranch(): ProjectBranchContextValue | null {
  return useContext(ProjectBranchContext);
}

export function useProjectBranch(): ProjectBranchContextValue {
  const context = useContext(ProjectBranchContext);
  if (!context) {
    throw new Error(
      defineSourceText("useProjectBranch must be used within ProjectBranchProvider"),
    );
  }
  return context;
}
