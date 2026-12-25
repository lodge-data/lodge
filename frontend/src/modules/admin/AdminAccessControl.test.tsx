// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/providers/ConfirmProvider";

const client = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", async (actual) => ({
  ...(await actual<typeof import("@/api/client")>()),
  apiFetch: client.apiFetch,
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: () => true,
    canOpen: () => true,
    systemAdmin: true,
  }),
}));
vi.mock("@/hooks/useIsSystemAdmin", () => ({
  useIsSystemAdmin: () => true,
}));

vi.mock("@/hooks/useAdminTenants", () => ({
  useAdminTenants: () => ({
    tenants: [{ id: "tenant-1", name: "Default Tenant" }],
    error: null,
  }),
}));

import { sourceText } from "@/lib/i18n";
import { AdminAccessControl } from "./AdminAccessControl";
import {
  getGovernanceModes,
  getPrimaryTabs,
  getRulesModes,
  getVerifyModes,
  resolveLinkedAccessView,
} from "./accessControlTabs";

describe("accessControlTabs", () => {
  it("resolves every legacy and new deep-link tab param to its consolidated view", () => {
    expect(resolveLinkedAccessView(null)).toEqual({ tab: "changes" });
    expect(resolveLinkedAccessView("who-sees-what")).toEqual({
      tab: "changes",
    });
    expect(resolveLinkedAccessView("changes")).toEqual({ tab: "changes" });
    expect(resolveLinkedAccessView("live")).toEqual({
      tab: "verify",
      verifyMode: "live",
    });
    expect(resolveLinkedAccessView("check")).toEqual({
      tab: "verify",
      verifyMode: "check",
    });
    expect(resolveLinkedAccessView("view-as")).toEqual({
      tab: "verify",
      verifyMode: "view-as",
    });
    expect(resolveLinkedAccessView("persona-checks")).toEqual({
      tab: "verify",
      verifyMode: "persona-checks",
    });
    expect(resolveLinkedAccessView("rules")).toEqual({
      tab: "rules",
      rulesMode: "rules",
    });
    expect(resolveLinkedAccessView("dimensions")).toEqual({
      tab: "rules",
      rulesMode: "dimensions",
    });
    expect(resolveLinkedAccessView("benchmarks")).toEqual({
      tab: "rules",
      rulesMode: "benchmarks",
    });
    expect(resolveLinkedAccessView("people")).toEqual({ tab: "people" });
    expect(resolveLinkedAccessView("roles")).toEqual({
      tab: "governance",
      governanceMode: "roles",
    });
    expect(resolveLinkedAccessView("markings")).toEqual({
      tab: "governance",
      governanceMode: "markings",
    });
  });

  it("keeps all 10 surfaces reachable across 5 primary tabs and permission-filtered sub-modes", () => {
    const full = { read: true, check: true, roles: true, markings: true };
    expect(getPrimaryTabs(full, sourceText)).toEqual([
      ["changes", "Changes"],
      ["verify", "Verify"],
      ["rules", "Rules"],
      ["people", "People"],
      ["governance", "Roles & Markings"],
    ]);
    expect(getVerifyModes(full, sourceText).map(([id]) => id)).toEqual([
      "live",
      "check",
      "view-as",
      "persona-checks",
    ]);
    expect(getRulesModes(full, sourceText).map(([id]) => id)).toEqual([
      "rules",
      "dimensions",
      "benchmarks",
    ]);
    expect(getGovernanceModes(full, sourceText).map(([id]) => id)).toEqual([
      "roles",
      "markings",
    ]);

    expect(
      getPrimaryTabs(
        { read: false, check: false, roles: true, markings: false },
        sourceText,
      ),
    ).toEqual([["governance", "Roles"]]);
    expect(
      getPrimaryTabs(
        { read: false, check: false, roles: false, markings: true },
        sourceText,
      ),
    ).toEqual([["governance", "Markings"]]);
    expect(
      getVerifyModes(
        { read: true, check: false, roles: false, markings: false },
        sourceText,
      ),
    ).toEqual([["view-as", "View as"]]);
  });
});

describe("AdminAccessControl", () => {
  it("starts system administrators with a dedicated tenant selector", () => {
    const markup = renderToStaticMarkup(
      <MemoryRouter>
        <AdminAccessControl />
      </MemoryRouter>,
    );

    expect(markup).toContain("Select a tenant");
    expect(markup).toContain("Default Tenant");
    expect(markup).not.toContain("Roles");
    expect(markup).not.toContain("Data scopes");
    expect(markup).not.toContain("Data markings");
  });

  it("opens the tenant of a project a link names", async () => {
    client.apiFetch.mockImplementation((path: string) => {
      if (path === "/admin/projects?view=summary")
        return Promise.resolve([
          { id: "p0", tenant_id: "tenant-0" },
          { id: "p9", tenant_id: "tenant-1" },
        ]);
      if (path === "/admin/access/projects")
        return Promise.resolve({ projects: [{ id: "p9", name: "Acme" }] });
      return new Promise(() => undefined);
    });
    (
      globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
    ).IS_REACT_ACT_ENVIRONMENT = true;
    const host = document.createElement("div");
    const root = createRoot(host);
    await act(async () => {
      root.render(
        <ConfirmProvider>
          <MemoryRouter initialEntries={["/admin/access-control?project=p9"]}>
            <AdminAccessControl />
          </MemoryRouter>
        </ConfirmProvider>,
      );
    });
    const select = Array.from(host.querySelectorAll("select")).find((item) =>
      Array.from(item.options).some((option) => option.value === "tenant-1"),
    );
    expect(select?.value).toBe("tenant-1");
    expect(host.textContent).not.toContain("Choose a tenant");
    expect(client.apiFetch).toHaveBeenCalledWith(
      "/admin/access/projects",
      expect.anything(),
    );
    act(() => root.unmount());
  });

  it("opens Verify -> Persona checks and switches to View as from a legacy link", async () => {
    client.apiFetch.mockImplementation((path: string) => {
      if (path === "/admin/projects?view=summary")
        return Promise.resolve([{ id: "p9", tenant_id: "tenant-1" }]);
      if (path === "/admin/access/projects")
        return Promise.resolve({ projects: [{ id: "p9", name: "Acme" }] });
      if (path.endsWith("/options"))
        return Promise.resolve({
          users: [],
          groups: [],
          roles: [],
          guests: [],
          service_accounts: [],
          identity_namespaces: [],
          asset_kinds: [],
          capabilities: [],
        });
      if (path.endsWith("/personas"))
        return Promise.resolve({ personas: [], max: 20, compare_max: 4 });
      if (path.endsWith("/view-as"))
        return Promise.resolve({ sessions: [], apps: [], guests: [] });
      if (path.endsWith("/persona-checks"))
        return Promise.resolve({
          personas: [],
          latest_run: null,
          unapproved: 0,
        });
      return Promise.resolve({});
    });
    (
      globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
    ).IS_REACT_ACT_ENVIRONMENT = true;
    const host = document.createElement("div");
    const root = createRoot(host);
    await act(async () => {
      root.render(
        <ConfirmProvider>
          <MemoryRouter
            initialEntries={[
              "/admin/access-control?project=p9&tab=persona-checks",
            ]}
          >
            <AdminAccessControl />
          </MemoryRouter>
        </ConfirmProvider>,
      );
    });
    const tabs = Array.from(
      host.querySelectorAll<HTMLButtonElement>('[role="tab"]'),
    );
    const verifyTab = tabs.find((item) => item.textContent?.includes("Verify"));
    const personaTab = tabs.find((item) =>
      item.textContent?.includes("Persona checks"),
    );
    const viewAsTab = tabs.find((item) => item.textContent === "View as");
    expect(verifyTab?.getAttribute("aria-selected")).toBe("true");
    expect(personaTab?.getAttribute("aria-selected")).toBe("true");
    expect(viewAsTab).toBeDefined();

    await act(async () => viewAsTab!.click());
    expect(viewAsTab?.getAttribute("aria-selected")).toBe("true");
    expect(host.textContent).toContain("See the project exactly as someone");
    act(() => root.unmount());
  });
});
