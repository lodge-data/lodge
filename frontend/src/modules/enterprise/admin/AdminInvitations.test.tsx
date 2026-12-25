import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const access = vi.hoisted(() => ({
  administrator: false,
  systemAdmin: false,
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: () => false,
    canOpen: () => true,
    systemAdmin: access.systemAdmin,
    administrator: access.administrator,
  }),
}));
vi.mock("@/hooks/useAdminTenants", () => ({
  useAdminTenants: () => ({
    tenants: [{ id: "t-1", name: "Acme Corp" }],
    error: null,
  }),
}));
vi.mock("@/api/client", () => ({ apiFetch: () => new Promise(() => {}) }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));

import { AdminInvitations } from "./AdminInvitations";

const render = () => renderToStaticMarkup(<AdminInvitations />);

describe("AdminInvitations", () => {
  beforeEach(() => {
    access.administrator = false;
    access.systemAdmin = false;
  });

  it("gives a tenant user manager neither a tenant picker nor the admin checkbox", () => {
    const html = render();
    expect(html).not.toContain("Acme Corp");
    expect(html).not.toContain("Admin on first login");
  });

  it("offers the admin checkbox to a tenant administrator, still without a picker", () => {
    access.administrator = true;
    const html = render();
    expect(html).toContain("Admin on first login");
    expect(html).not.toContain("Acme Corp");
  });

  it("gives a system admin the tenant picker", () => {
    access.systemAdmin = true;
    access.administrator = true;
    const html = render();
    expect(html).toContain("Acme Corp");
    expect(html).toContain("Whole deployment");
  });
});
