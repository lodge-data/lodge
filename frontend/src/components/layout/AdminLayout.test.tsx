import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminAccess: () => ({
    status: "ready",
    access: {
      systemAdmin: true,
      administrator: true,
      capabilities: new Set(),
      entitlements: {
        sso: true,
        scim: true,
        audit_destinations: true,
        lodge_ai_scoring: true,
        enterprise_admin: true,
        audit_log: true,
        compliance: true,
      },
      markingOperator: true,
    },
  }),
}));

vi.mock("./AdminSidebar", () => ({
  AdminSidebar: () => <aside data-testid="sidebar" />,
}));
vi.mock("./DeferredBroadcastBanner", () => ({
  DeferredBroadcastBanner: () => null,
}));
vi.mock("./TopBar", () => ({
  TopBar: () => <header data-testid="topbar" />,
}));

import { AdminLayout } from "./AdminLayout";

describe("AdminLayout", () => {
  it("establishes positioning containing blocks on the viewport shell and main scroll area", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={["/admin/access-control"]}>
        <AdminLayout />
      </MemoryRouter>,
    );
    expect(html).toContain(
      'class="relative h-screen w-screen overflow-hidden"',
    );
    expect(html).toContain(
      'id="main-content" class="relative flex-1 overflow-y-auto p-4"',
    );
  });
});
