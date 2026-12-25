import { useCallback } from "react";
import { useNavigate } from "react-router-dom";

import { modelWorkspaceUrl } from "@/modules/models/modelWorkspaceUrl";
import type { NamedCreateAction } from "@/modules/workspace/namedCreate";
import type {
  ProjectWorkspaceCreateSpec,
  ProjectWorkspaceDialog,
  SourceBoundWorkspaceKind,
} from "@/modules/workspace/projectWorkspaceCreateActions";

interface ProjectWorkspaceCreateActionOptions {
  projectId: string | undefined;
  /** The folder being browsed, carried to flows that open elsewhere. */
  folderId?: string;
  setNameTarget: (action: NamedCreateAction) => void;
  setOpenDialog: (dialog: ProjectWorkspaceDialog) => void;
  setPickTarget: (kind: SourceBoundWorkspaceKind) => void;
}

export function useProjectWorkspaceCreateAction({
  projectId,
  folderId,
  setNameTarget,
  setOpenDialog,
  setPickTarget,
}: ProjectWorkspaceCreateActionOptions) {
  const navigate = useNavigate();

  return useCallback(
    (spec: ProjectWorkspaceCreateSpec) => {
      if (!projectId) return;
      switch (spec.action.mode) {
        case "blank-form":
        case "create-and-navigate":
          setNameTarget(spec.action);
          return;
        case "upload-files":
          setOpenDialog("upload");
          return;
        case "open-model-studio":
          navigate(modelWorkspaceUrl(projectId, { creating: true, folderId }));
          return;
        case "pick-source":
          setPickTarget(spec.action.targetKind);
          return;
        case "install-app-template":
          setOpenDialog("install-app-template");
      }
    },
    [
      folderId,
      navigate,
      projectId,
      setNameTarget,
      setOpenDialog,
      setPickTarget,
    ],
  );
}
