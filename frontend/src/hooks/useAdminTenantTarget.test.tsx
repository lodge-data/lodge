import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useAdminTenantTarget } from "./useAdminTenantTarget";

const state = vi.hoisted(() => ({
  isSystemAdmin: true,
  userTenantId: null as string | null,
  activeProjectTenantId: null as string | null,
  tenants: [
    { id: "lodge-labs", name: "Lodge Labs, Inc." },
    { id: "acme", name: "Acme" },
    { id: "foundry-co", name: "Foundry Metals" },
  ],
}));

vi.mock("@/hooks/useIsSystemAdmin", () => ({
  useIsSystemAdmin: () => state.isSystemAdmin,
}));
vi.mock("@/hooks/useAdminTenants", () => ({
  useAdminTenants: (enabled: boolean) => ({
    tenants: enabled ? state.tenants : [],
    error: null,
  }),
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { tenant_id: state.userTenantId } }),
}));
vi.mock("@/hooks/useActiveProject", () => ({
  useOptionalActiveProject: () =>
    state.activeProjectTenantId === null
      ? null
      : { id: "project", name: "Project", tenant_id: state.activeProjectTenantId },
}));

function targetFor(requestedTenantId: string | null): string {
  function Probe() {
    const { tenantId } = useAdminTenantTarget(requestedTenantId);
    return <span>{tenantId}</span>;
  }
  return renderToStaticMarkup(<Probe />).replace(/<\/?span>/g, "");
}

describe("useAdminTenantTarget", () => {
  beforeEach(() => {
    state.isSystemAdmin = true;
    state.userTenantId = null;
    state.activeProjectTenantId = null;
  });

  it("defaults a system admin to the tenant of the project open in the header", () => {
    state.activeProjectTenantId = "acme";
    expect(targetFor(null)).toBe("acme");
  });

  it("prefers an explicit deep-linked tenant over the active project", () => {
    state.activeProjectTenantId = "acme";
    expect(targetFor("foundry-co")).toBe("foundry-co");
  });

  it("falls back to the first tenant when no project is active", () => {
    expect(targetFor(null)).toBe("lodge-labs");
  });

  it("ignores an active project whose tenant is not in the admin's list", () => {
    state.activeProjectTenantId = "unknown-tenant";
    expect(targetFor(null)).toBe("lodge-labs");
  });

  it("keeps a tenant-bound admin on their own tenant", () => {
    state.isSystemAdmin = false;
    state.userTenantId = "foundry-co";
    state.activeProjectTenantId = "acme";
    expect(targetFor(null)).toBe("foundry-co");
  });
});
