import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("./TenantRoleGrants", () => ({
  TenantRoleGrants: () => null,
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => async () => true,
}));
const access = vi.hoisted(() => ({
  manage: true,
  held: null as Set<string> | null,
}));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: (capability: string) =>
      capability === "tenant.user.manage" ? access.manage : true,
    canOpen: () => true,
    systemAdmin: false,
    administrator: access.held === null,
    mayConfer: (capability: string) =>
      access.held === null || access.held.has(capability),
  }),
}));

import { AccessControlRoles } from "./AccessControlRoles";
import type { CapabilitySpec, RoleDefinition } from "./accessControlTypes";

const capabilities: CapabilitySpec[] = [
  {
    name: "agent.tool.read",
    domain: "agent",
    scope: "project",
    grade: "read",
    description: "Use read-only agent tools",
    reserved: false,
  },
  {
    name: "agent.shell.use",
    domain: "agent",
    scope: "project",
    grade: "govern",
    description: "Use the agent shell",
    reserved: false,
  },
  {
    name: "tenant.user.manage",
    domain: "tenant",
    scope: "tenant",
    grade: "govern",
    description: "Manage tenant users",
    reserved: false,
  },
  {
    name: "tenant.administer",
    domain: "tenant",
    scope: "tenant",
    grade: "govern",
    description: "Act as the tenant's administrator",
    reserved: true,
  },
];

function role(overrides: Partial<RoleDefinition>): RoleDefinition {
  return {
    id: "r1",
    key: "custom_role",
    name: "Custom role",
    description: null,
    scope: "tenant",
    project_id: null,
    capabilities: ["tenant.user.manage"],
    builtin: false,
    public_label: "member",
    ...overrides,
  };
}

function render(roles: RoleDefinition[]) {
  return renderToStaticMarkup(
    <AccessControlRoles
      roles={roles}
      capabilities={capabilities}
      principals={[]}
      projects={[]}
      tenantId={null}
      onChanged={async () => undefined}
    />,
  );
}

describe("AccessControlRoles", () => {
  it("opens a built-in role read-only with its whole definition", () => {
    const html = render([
      role({
        id: "admin",
        key: "tenant_admin",
        name: "Tenant administrator",
        builtin: true,
        public_label: "admin",
        capabilities: ["tenant.user.manage", "tenant.administer"],
      }),
    ]);

    expect(html).toContain("Tenant administrator");
    expect(html).toContain("tenant_admin");
    // Every capability it carries, reserved authority included.
    expect(html).toContain("tenant.user.manage");
    expect(html).toContain("tenant.administer");
    // Capabilities it does not carry are not listed as if it did.
    expect(html).not.toContain("agent.shell.use");
    expect(html).toContain("Built-in roles cannot be changed");
    expect(html).not.toContain("Save role");
    expect(html).not.toContain(">Delete<");
    expect(html).toContain("Duplicate");
  });

  it("opens a custom role in the editor for a manager", () => {
    const html = render([role({})]);

    expect(html).toContain("Save role");
    expect(html).toContain("Delete");
    // The full catalog is offered, grouped, with section selection.
    expect(html).toContain("agent.shell.use");
    expect(html).toContain("Select section");
    // Reserved authority is never offered to a custom role.
    expect(html).not.toContain("tenant.administer");
  });

  it("shows a reader every setting of a role but no way to change it", () => {
    access.manage = false;
    try {
      const html = render([role({ description: "Runs the user desk" })]);
      expect(html).toContain("Custom role");
      expect(html).toContain("Runs the user desk");
      expect(html).toContain("tenant.user.manage");
      expect(html).not.toContain("Save role");
      expect(html).not.toContain("Delete");
      expect(html).not.toContain("New role");
      expect(html).not.toContain("Duplicate");
    } finally {
      access.manage = true;
    }
  });

  it("disables capabilities above the caller's own ceiling", () => {
    access.held = new Set(["tenant.user.manage"]);
    try {
      const html = render([role({})]);
      expect(html).toContain(
        "You do not hold this, so you cannot add or remove it.",
      );
    } finally {
      access.held = null;
    }
  });
});
