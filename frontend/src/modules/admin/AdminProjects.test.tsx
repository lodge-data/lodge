import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
const state = vi.hoisted(() => ({
  inventoryReady: false,
  inventoryLoading: true,
  loadError: null as string | null,
  canOpen: true,
  canSettingsWrite: true,
}));
vi.mock("./useAdminProjects", async (original) => ({
  ...(await original<typeof import("./useAdminProjects")>()),
  useAdminProjects: () => ({
    ...state,
    loading: false,
    load: vi.fn(),
    projects: [
      {
        id: "one",
        name: "Project one",
        description: null,
        owner_id: "owner",
        owner_display_name: "Owner one",
        owner_email: "owner@example.test",
        tenant_id: null,
        created_at: "2026-10-01T00:00:00Z",
        updated_at: "2026-10-01T00:00:00Z",
        member_count: 3,
        active_asset_count: 456,
        archived_asset_count: 0,
        last_activity_at: null,
        irb_metadata: null,
        export_controls: null,
        ferpa_protected: false,
        active_entity_graph_revision_id: null,
        can_open: state.canOpen,
        can_view_members: state.canOpen,
        can_edit: state.canOpen,
        can_delete: state.canOpen,
      },
    ],
  }),
}));
vi.mock("@/providers/AuthProvider", () => ({ useAuth: () => ({ user: { user_id: "admin" } }) }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/hooks/useIsSystemAdmin", () => ({ useIsSystemAdmin: () => false }));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: (capability: string) =>
      capability === "tenant.settings.write" && state.canSettingsWrite,
    canOpen: () => true,
    systemAdmin: false,
  }),
}));
vi.mock("@/hooks/useAdminTenants", () => ({
  useAdminTenants: () => ({ tenants: [], error: null }),
}));
vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
    rich: (text: string, values: Record<string, unknown>) =>
      text
        .replace(/<\/?tag0>/g, "")
        .replace(/\{(\w+)\}/g, (_, key: string) => String(values[key])),
  }),
}));
import { AdminProjects } from "./AdminProjects";
function html() {
  return renderToStaticMarkup(
    <MemoryRouter>
      <AdminProjects />
    </MemoryRouter>,
  );
}
beforeEach(() => {
  state.inventoryReady = false;
  state.inventoryLoading = true;
  state.loadError = null;
  state.canOpen = true;
  state.canSettingsWrite = true;
});
describe("admin project rows before counting", () => {
  it("renders usable actions and pending cells without fake totals", () => {
    const rendered = html();
    expect(rendered).toContain('href="/projects/one/workspace"');
    expect(rendered).toContain("Project one");
    expect(rendered).toContain("Owner one");
    expect(rendered).toContain("Loading counts...");
    expect(rendered).not.toContain("456");
    expect(rendered).not.toContain("active assets");
    expect(rendered).not.toContain("No projects yet");
  });
  it("renders exact counts once the full inventory arrives", () => {
    state.inventoryReady = true;
    state.inventoryLoading = false;
    const rendered = html();
    expect(rendered).toContain("456 active assets");
    expect(rendered).toContain("incl. owner");
    expect(rendered).not.toContain("Loading counts...");
  });
  it("shows count failures while keeping project actions", () => {
    state.inventoryLoading = false;
    state.loadError = "Failed to load project counts: Timed out";
    const rendered = html();
    expect(rendered).toContain(state.loadError);
    expect(rendered).toContain('href="/projects/one/workspace"');
    expect(rendered).not.toContain("456");
  });
});
describe("admin project rows for a caller without project authority", () => {
  it("offers only the actions the project routes would accept", () => {
    state.canOpen = false;
    state.canSettingsWrite = false;
    const rendered = html();
    expect(rendered).toContain("Project one");
    expect(rendered).not.toContain('href="/projects/one/workspace"');
    expect(rendered).not.toContain('href="/projects/one/members"');
    expect(rendered).not.toContain("Edit Project one");
    expect(rendered).not.toContain("Delete Project one");
    expect(rendered).not.toContain("New project");
  });
});
