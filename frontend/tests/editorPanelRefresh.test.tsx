// @vitest-environment jsdom
import { act, createElement, type ComponentType } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
vi.mock("@/hooks/useAdminAccess", () => ({ useAdminCan: () => ({ can: () => true, mayConfer: () => true }) }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => async () => true }));
vi.mock("@/modules/admin/TenantRoleGrants", () => ({ TenantRoleGrants: () => null }));
import { NodeConfigEditor, FunctionSettingsEditor } from "@/modules/research-agent/workspaces/WorkflowAutomationSettings";
import { AccessControlRoles } from "@/modules/admin/AccessControlRoles";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const host = document.createElement("div");
document.body.append(host);
const root = createRoot(host);
const schema = { type: "object", properties: { query: { type: "string", title: "Query" } } };
const node = { id: "row-one", definition_id: "workflow-one", node_key: "step-one", node_type: "function", config: { query: "Original", settings: { query: "Original" } } };
const noop = async () => {};
function render(component: unknown, props: Record<string, unknown>) {
  act(() => root.render(createElement(component as ComponentType<Record<string, unknown>>, props)));
}
function field() { return host.querySelector('input:not([disabled]):not([type="number"]):not([placeholder="Filter"])') as HTMLInputElement; }
function edit(value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field(), value);
    field().dispatchEvent(new Event("input", { bubbles: true }));
  });
}
afterEach(() => act(() => root.render(null)));

describe("editor panel refresh", () => {
  it.each([
    { name: "node settings", component: NodeConfigEditor, props: { node, nodeTypeDefinition: { draft_config_schema: schema }, onSaveConfig: noop } },
    { name: "function settings", component: FunctionSettingsEditor, props: { node, functionAsset: { id: "function-one", settings_schema: schema }, onSaveSettings: noop } },
  ])("preserves $name when saving another workflow step recreates row IDs", ({ component, props }) => {
    render(component, props);
    edit("Unsaved query");
    const refreshed = JSON.parse(JSON.stringify(props));
    refreshed.node.id = "recreated-row";
    render(component, { ...refreshed, onSaveConfig: noop, onSaveSettings: noop });
    expect(field().value).toBe("Unsaved query");
    render(component, { ...refreshed, node: { ...refreshed.node, node_key: "other-step", config: { query: "Other", settings: { query: "Other" } } } });
    expect(field().value).toBe("Other");
  });

  it("refreshes a clean role while preserving an edited role", () => {
    const role = { id: "role-one", name: "Original", key: "custom", scope: "tenant", description: null, capabilities: ["tenant.user.manage"], builtin: false, public_label: "member" };
    const props = { roles: [role], capabilities: [], principals: [], projects: [], tenantId: "tenant-one", onChanged: noop };
    render(AccessControlRoles, props);
    render(AccessControlRoles, { ...props, roles: [{ ...role, name: "Server update" }] });
    expect(field().value).toBe("Server update");
    edit("Unsaved name");
    render(AccessControlRoles, { ...props, roles: [{ ...role, name: "Another server update" }] });
    expect(field().value).toBe("Unsaved name");
    render(AccessControlRoles, { ...props, roles: [{ ...role, id: "other-role", name: "Other" }] });
    expect(field().value).toBe("Other");
  });
});
