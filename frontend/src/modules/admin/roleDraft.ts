import type { RoleDefinition } from "./accessControlTypes";

/** What the panel is showing: an existing role, or a new role being drafted. */
export type RoleDraft = {
  /** The role being edited or viewed; null while creating a new one. */
  role: RoleDefinition | null;
  name: string;
  key: string;
  description: string;
  scope: "project" | "tenant";
  projectId: string;
  capabilities: Set<string>;
};

export function draftFromRole(role: RoleDefinition): RoleDraft {
  return {
    role,
    name: role.name,
    key: role.key,
    description: role.description ?? "",
    scope: role.scope,
    projectId: role.project_id ?? "",
    capabilities: new Set(role.capabilities),
  };
}

export function emptyDraft(): RoleDraft {
  return {
    role: null,
    name: "",
    key: "",
    description: "",
    scope: "project",
    projectId: "",
    capabilities: new Set(),
  };
}
