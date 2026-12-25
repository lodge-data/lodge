import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const access = vi.hoisted(() => ({
  capabilities: new Set<string>(),
  systemAdmin: false,
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: (capability: string) => access.capabilities.has(capability),
    canOpen: () => true,
    systemAdmin: access.systemAdmin,
  }),
}));

vi.mock("@/modules/admin/integrations/EmailDeliverySection", () => ({
  EmailDeliverySection: () => <div>Email delivery settings</div>,
}));
vi.mock("@/modules/admin/integrations/FirecrawlSection", () => ({
  FirecrawlSection: () => <div>Firecrawl settings</div>,
}));
vi.mock("@/modules/admin/integrations/ConnectorAppsSection", () => ({
  ConnectorAppsSection: () => <div>Connector sign-in settings</div>,
}));

import { AdminIntegrations } from "./AdminIntegrations";

function renderAt(url: string) {
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <AdminIntegrations />
    </MemoryRouter>,
  );
}

describe("AdminIntegrations", () => {
  beforeEach(() => {
    access.systemAdmin = false;
    access.capabilities = new Set([
      "tenant.settings.read",
      "tenant.communication.manage",
      "tenant.integration.manage",
    ]);
  });

  it("opens email delivery from the tab query parameter", () => {
    expect(renderAt("/admin/integrations?tab=email-delivery")).toContain(
      "Email delivery settings",
    );
  });

  it("opens connector sign-in from the tab query parameter", () => {
    expect(renderAt("/admin/integrations?tab=connector-apps")).toContain(
      "Connector sign-in settings",
    );
  });

  it("defaults unknown tabs to Firecrawl", () => {
    expect(renderAt("/admin/integrations?tab=unknown")).toContain(
      "Firecrawl settings",
    );
  });

  it("shows only the tabs the caller's grant covers", () => {
    access.capabilities = new Set(["tenant.integration.manage"]);
    const html = renderAt("/admin/integrations");
    expect(html).toContain("Connector sign-in");
    expect(html).not.toContain("Firecrawl");
    expect(html).not.toContain("Email delivery");
  });
});
