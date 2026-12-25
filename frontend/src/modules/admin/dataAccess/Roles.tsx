import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { AccessControlRoles } from "../AccessControlRoles";
import { accessControlRequest } from "../accessControlApi";
import type {
  CapabilitySpec,
  PrincipalOption,
  RoleDefinition,
} from "../accessControlTypes";
import { messageOf, type Named } from "./api";
import { ErrorNote } from "@/components/ui/section";

interface RolesResponse {
  roles: RoleDefinition[];
  capabilities: CapabilitySpec[];
  projects: Named[];
}
export function AccessRoles({ tenantId }: { tenantId: string | null }) {
  const [roles, setRoles] = useState<RoleDefinition[]>([]);
  const [capabilities, setCapabilities] = useState<CapabilitySpec[]>([]);
  const [projects, setProjects] = useState<Named[]>([]);
  const [principals, setPrincipals] = useState<PrincipalOption[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    const request = accessControlRequest(tenantId);
    const [project, tenant, users, groups] = await Promise.all([
      apiFetch<RolesResponse>("/admin/roles?scope=project", request),
      apiFetch<RolesResponse>("/admin/roles?scope=tenant", request),
      (async () => {
        const users: {
          id: string;
          email: string;
          display_name: string | null;
        }[] = [];
        let offset = 0;
        while (true) {
          const page = await apiFetch<{ users: typeof users; total: number }>(
            `/admin/users?limit=200&offset=${offset}`,
            request,
          );
          users.push(...page.users);
          offset += page.users.length;
          if (offset >= page.total || page.users.length === 0) return { users };
        }
      })(),
      apiFetch<Named[]>("/groups", request),
    ]);
    setRoles([...tenant.roles, ...project.roles]);
    // The tenant catalog is a superset: it describes tenant-only capabilities
    // too, and the role editor filters by each role's own scope.
    setCapabilities(tenant.capabilities);
    setProjects(project.projects);
    setPrincipals([
      ...users.users.map((user) => ({
        id: user.id,
        kind: "user" as const,
        label: user.display_name || user.email,
      })),
      ...groups.map((group) => ({
        id: group.id,
        kind: "group" as const,
        label: group.name,
      })),
    ]);
  }, [tenantId]);
  useEffect(() => {
    void load().catch((e) => setError(messageOf(e)));
  }, [load]);
  if (error)
    return (
      <div className="p-6">
        <ErrorNote>{error}</ErrorNote>
      </div>
    );
  return (
    <AccessControlRoles
      roles={roles}
      capabilities={capabilities}
      principals={principals}
      projects={projects}
      tenantId={tenantId}
      onChanged={load}
    />
  );
}
