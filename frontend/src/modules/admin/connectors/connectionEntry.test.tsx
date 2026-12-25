import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { isValidElement, type ReactNode } from "react";

const harness = vi.hoisted(() => ({
  states: [] as unknown[],
  cursor: 0,
  setup: {} as Record<string, unknown>,
}));
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => {
    const index = harness.cursor++;
    if (!(index in harness.states)) harness.states[index] = initial;
    return [
      harness.states[index],
      (next: unknown) => {
        harness.states[index] = next;
      },
    ];
  },
}));
vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  defineSourceText: (text: string, values: Record<string, string> = {}) =>
    text.replace(/\{(\w+)\}/g, (_, key) => values[key] ?? key),
}));
vi.mock("./connectorSetup/useConnectorSetup", () => ({
  useConnectorSetup: () => harness.setup,
}));
vi.mock("./connectorSetup/OAuthAppWalkthrough", () => ({
  OAuthAppWalkthrough: () => null,
}));
vi.mock("./connectorSetup/ConnectionManager", () => ({
  ConnectionManager: () => null,
}));
vi.mock("./connectorSetup/ConnectionAccessStep", () => ({
  ConnectionAccessStep: () => null,
}));
vi.mock("@/components/workbench/ConfigurationWalkthrough", () => ({
  ConfigurationWalkthrough: ({ children }: { children: ReactNode }) => (
    <section>{children}</section>
  ),
}));
import { Button } from "@/components/ui/button";
import type { AddConnectorDialogProps } from "./connectorSetup/types";
import { AddConnectorDialog } from "./AddConnectorDialog";
import { OAuthAppWalkthrough } from "./connectorSetup/OAuthAppWalkthrough";
import { ConnectionManager } from "./connectorSetup/ConnectionManager";

const props = {
  projects: [{ id: "project-1", name: "Project" }],
  initialProjectId: "project-1",
  initialConnectorType: "quickbooks",
  lockProjectId: true,
  oauthNext: "/workspace",
  onClose: vi.fn(),
  onCreated: vi.fn(),
};
function render(input: AddConnectorDialogProps = props) {
  harness.cursor = 0;
  return AddConnectorDialog(input);
}
function button(node: ReactNode, label: string): (() => void) | undefined {
  if (Array.isArray(node))
    return node.map((child) => button(child, label)).find(Boolean);
  if (!isValidElement<{ children?: ReactNode; onClick?: () => void }>(node))
    return;
  if ((node.type === "button" || node.type === Button) && node.props.children === label)
    return node.props.onClick;
  return button(node.props.children, label);
}
beforeEach(() => {
  harness.states = [];
  harness.cursor = 0;
  harness.setup = {
    step: 0,
    setStep: vi.fn(),
    access: { audience: "personal" },
    setAccess: vi.fn(),
    accountId: "",
    setAccountId: vi.fn(),
    accountOptions: [],
    canShareTenant: true,
    policy: {},
    supportedActions: ["read"],
    connectionCheck: "unavailable",
    setRetry: vi.fn(),
    canConfigureProvider: true,
    oauthApp: { app_name: "Intuit" },
    selectedSpec: {
      connector_type: "quickbooks",
      display_name: "QuickBooks Online",
      supports_oauth: true,
    },
    setSelectedType: vi.fn(),
    projectId: "project-1",
    setConfig: vi.fn(),
    stages: ["account", "source", "review"],
    titles: {},
    stage: "account",
  };
});
describe("connector setup entry points", () => {
  it("opens the provider library from an unconstrained connections manager", () => {
    const input = { ...props, initialConnectorType: null };
    button(render(input), "Manage connected accounts")!();
    render(input).props.onConnect();
    expect(harness.setup.setSelectedType).toHaveBeenCalledWith(null);
  });
  it.each(["quickbooks", "gmail", "salesforce"])(
    "opens %s provider setup with the current project and returns after save",
    (provider) => {
      harness.setup.selectedSpec = {
        connector_type: provider,
        display_name: provider,
        supports_oauth: true,
      };
      const dialog = render();
      expect(renderToStaticMarkup(dialog)).toContain(`Set up ${provider}`);
      button(dialog, `Set up ${provider}`)!();
      const wizard = render();
      expect(wizard.type).toBe(OAuthAppWalkthrough);
      expect(wizard.props).toMatchObject({
        connectorType: provider,
        projectId: "project-1",
        app: harness.setup.oauthApp,
      });
      wizard.props.onSaved();
      expect(harness.setup.setRetry).toHaveBeenCalled();
      expect(render().type).not.toBe(OAuthAppWalkthrough);
      expect(harness.setup.setAccess).not.toHaveBeenCalled();
    },
  );
  it("does not expose provider setup without the server's permission", () => {
    harness.setup.canConfigureProvider = false;
    const dialog = render();
    expect(button(dialog, "Set up QuickBooks Online")).toBeUndefined();
    expect(renderToStaticMarkup(dialog)).toContain(
      "Ask your organization administrator",
    );
  });
  it("closing provider setup preserves the connection's selected access", () => {
    button(render(), "Set up QuickBooks Online")!();
    render().props.onClose();
    expect(render().type).not.toBe(OAuthAppWalkthrough);
    expect(harness.setup.setAccess).not.toHaveBeenCalled();
    expect(props.onClose).not.toHaveBeenCalled();
  });
  it("does not carry an open provider setup across projects", () => {
    button(render(), "Set up QuickBooks Online")!();
    harness.setup.projectId = "project-2";
    expect(render().type).not.toBe(OAuthAppWalkthrough);
  });
  it("connected accounts can start a new connection while preserving the required provider", () => {
    button(render(), "Manage connected accounts")!();
    const manager = render();
    expect(manager.type).toBe(ConnectionManager);
    manager.props.onConnect();
    expect(harness.setup.setAccountId).toHaveBeenCalledWith("");
    expect(harness.setup.setStep).toHaveBeenCalledWith(0);
    expect(harness.setup.setSelectedType).toHaveBeenCalledWith("quickbooks");
    expect(render().type).not.toBe(ConnectionManager);
  });
});
