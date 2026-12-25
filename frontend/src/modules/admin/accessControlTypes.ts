export interface CapabilitySpec {
  name: string;
  domain: string;
  description: string;
  grade: string;
  scope: "project" | "tenant";
  /** Held only by the built-in administrator role; never offered to a custom role. */
  reserved: boolean;
}

export interface RoleDefinition {
  id: string;
  project_id: string | null;
  scope: "project" | "tenant";
  key: string;
  name: string;
  description: string | null;
  capabilities: string[];
  builtin: boolean;
  public_label: "member" | "admin";
}

/**
 * The built-in tenant administrator role. Its grants mirror each account's
 * administrator setting (the server's only writer), so it is never granted or
 * revoked directly; the Users page's administrator toggle changes it.
 */
export function isTenantAdminRole(role: RoleDefinition): boolean {
  return role.builtin && role.scope === "tenant" && role.key === "tenant_admin";
}

export interface PrincipalOption {
  id: string;
  label: string;
  kind: "user" | "group";
}
