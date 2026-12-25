// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GuestRow } from "@/modules/admin/adminGuestsApi";

const state = vi.hoisted(() => ({
  caps: new Set(["tenant.user.read", "tenant.user.manage"]),
  projectGuests: [] as GuestRow[],
  orgGuests: [] as GuestRow[],
  listCalls: [] as Record<string, unknown>[],
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ can: (cap: string) => state.caps.has(cap) }),
}));

vi.mock("@/modules/admin/adminGuestsApi", () => ({
  guestsApiForTenant: () => ({
    list: vi.fn(async (params: Record<string, unknown>) => {
      state.listCalls.push(params);
      if (params.project_id) {
        return { total: state.projectGuests.length, items: state.projectGuests };
      }
      return { total: state.orgGuests.length, items: state.orgGuests };
    }),
    apps: vi.fn(async () => [
      { id: "app-1", name: "Athlete Portal", project_id: "proj-1" },
    ]),
    invite: vi.fn(),
    link: vi.fn(),
    sendLink: vi.fn(),
    suspend: vi.fn(),
    reinstate: vi.fn(),
    searchRecords: vi.fn(async () => ({ items: [] })),
  }),
}));

const { ProjectGuestsSection } = await import("./ProjectGuestsSection");

const GUEST_LINKED: GuestRow = {
  id: "g-1",
  email: "jordan@acme.io",
  display_name: "Jordan Ortiz",
  status: "active",
  created_via: "invite",
  is_minor: false,
  last_sign_in_at: null,
  verified_links: 1,
  consent_active: false,
  password_set: false,
  project_links: [
    {
      id: "l-1",
      entity_id: "e-1",
      entity_name: "Jordan Ortiz",
      entity_type: "athlete",
      status: "verified",
    },
  ],
};

const GUEST_UNLINKED: GuestRow = {
  id: "g-2",
  email: "maya@acme.io",
  display_name: "Maya Chen",
  status: "invited",
  created_via: "invite",
  is_minor: false,
  last_sign_in_at: null,
  verified_links: 0,
  consent_active: false,
  password_set: false,
};

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  state.caps = new Set(["tenant.user.read", "tenant.user.manage"]);
  state.projectGuests = [GUEST_LINKED];
  state.orgGuests = [GUEST_LINKED, GUEST_UNLINKED];
  state.listCalls = [];
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
});

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("ProjectGuestsSection", () => {
  it("renders guests linked to the project and switches to all org guests", async () => {
    await act(async () => {
      root.render(
        <MemoryRouter>
          <ProjectGuestsSection projectId="proj-1" tenantId="t-1" />
        </MemoryRouter>,
      );
    });
    await flush();

    expect(container.textContent).toContain("Jordan Ortiz");
    expect(container.textContent).toContain("Active");
    expect(container.textContent).not.toContain("Maya Chen");

    const allOrgTab = Array.from(container.querySelectorAll('[role="tab"]')).find(
      (btn) => btn.textContent?.includes("All org"),
    ) as HTMLButtonElement;
    expect(allOrgTab).toBeTruthy();

    await act(async () => {
      allOrgTab.click();
    });
    expect(container.textContent).toContain("Maya Chen");
    expect(container.textContent).toContain("Not linked to this project");
  });

  it("hides silently when the caller lacks tenant.user.read", async () => {
    state.caps = new Set();
    await act(async () => {
      root.render(
        <MemoryRouter>
          <ProjectGuestsSection projectId="proj-1" tenantId="t-1" />
        </MemoryRouter>,
      );
    });
    await flush();

    expect(container.querySelector('[data-testid="project-guests-section"]')).toBeNull();
  });
});
