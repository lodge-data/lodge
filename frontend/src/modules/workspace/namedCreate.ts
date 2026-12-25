import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import { createWorkspaceByKind } from "@/modules/publishing/api";

import {
  BLANK_FORM_NAMING,
  type BlankFormKind,
  type CreateAndNavigateAction,
  type NewItemNaming,
} from "./projectWorkspaceCreateActions";

/** A create action that asks for a name before it creates anything. */
export type NamedCreateAction =
  | { mode: "blank-form"; kind: BlankFormKind }
  | CreateAndNavigateAction;

export function namingFor(action: NamedCreateAction): NewItemNaming {
  return action.mode === "blank-form"
    ? BLANK_FORM_NAMING[action.kind]
    : action.naming;
}

export function createNamedItem(
  action: NamedCreateAction,
  projectId: string,
  name: string,
  folderId?: string,
): Promise<{ id: string }> {
  if (action.mode === "blank-form") {
    return createWorkspaceByKind({ kind: action.kind, project_id: projectId, name, library_folder_id: folderId });
  }
  return apiFetch<{ id: string }>(action.createPath, {
    method: "POST",
    body: JSON.stringify(action.createBody(projectId, name)),
    headers: libraryFolderHeaders(folderId),
  });
}
