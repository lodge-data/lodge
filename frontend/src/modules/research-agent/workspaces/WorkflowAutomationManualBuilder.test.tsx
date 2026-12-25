// @vitest-environment jsdom
import { act, createElement, isValidElement, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ManagedPipelineDefinition } from "@/modules/pipelines/api";
import type { AddConnectorCreatePayload } from "@/modules/admin/connectors/AddConnectorDialog";

const mocks = vi.hoisted(() => ({ createPipelineNodeConnector: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));
vi.mock("@/modules/admin/connectors/AddConnectorDialog", () => ({
  AddConnectorDialog: () => null,
}));
vi.mock("@/modules/pipelines/api", () => ({
  createPipelineNodeConnector: mocks.createPipelineNodeConnector,
}));
vi.mock("@/modules/pipelines/pipelineDetailHelpers", () => ({
  adminConnectorFromPipelineNode: (connector: { id: string; display_name: string }) =>
    connector,
  buildConnectorCreateInitialConfig: () => ({}),
}));

import { useWorkflowAutomationManualBuilder } from "./WorkflowAutomationManualBuilder";

const definition = {
  id: "definition-1",
  project_id: "project-1",
} as ManagedPipelineDefinition;

let root: Root;
let element: HTMLDivElement;
beforeEach(() => {
  vi.clearAllMocks();
  element = document.createElement("div");
  document.body.append(element);
  root = createRoot(element);
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
    .IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(async () => {
  await act(async () => root.unmount());
  element.remove();
});

function dialogCreate(node: ReactNode): ((payload: AddConnectorCreatePayload) => Promise<unknown>) | undefined {
  if (!isValidElement<{ children?: ReactNode; createConnector?: unknown }>(node)) return;
  if (typeof node.props.createConnector === "function")
    return node.props.createConnector as (payload: AddConnectorCreatePayload) => Promise<unknown>;
  const children = node.props.children;
  return (Array.isArray(children) ? children : [children])
    .map((child) => dialogCreate(child))
    .find(Boolean);
}

describe("creating a connector from an automation step", () => {
  it("sends the key, login, and access the person chose in the dialog", async () => {
    mocks.createPipelineNodeConnector.mockResolvedValue({
      definition,
      connector: { id: "new", display_name: "Games feed" },
    });
    let builder: ReturnType<typeof useWorkflowAutomationManualBuilder> | undefined;
    function Harness() {
      builder = useWorkflowAutomationManualBuilder({
        definition,
        graphNodesByKey: new Map(),
        nodeTypes: [],
        setConnectors: () => undefined,
        setTransforms: () => undefined,
        setDefinition: () => undefined,
        setSelectedNodeKey: () => undefined,
        reload: () => undefined,
      });
      return null;
    }
    await act(async () => root.render(createElement(Harness)));
    await act(async () => builder!.openCreateConnector("http_dataset", "sync"));

    const access = {
      audience: "projects" as const,
      project_ids: ["project-1"],
      allowed_actions: ["read"],
      background_enabled: true,
    };
    const create = dialogCreate(builder!.dialogs);
    expect(create).toBeDefined();
    await act(async () => {
      await create!({
        project_id: "project-1",
        connector_type: "http_dataset",
        display_name: "Games feed",
        config: {},
        credentials: {},
        reuse_credentials_from_connector_id: "saved-key",
        account_id: "login-1",
        access,
      });
    });

    expect(mocks.createPipelineNodeConnector).toHaveBeenCalledWith(
      "definition-1",
      "sync",
      expect.objectContaining({
        reuse_credentials_from_connector_id: "saved-key",
        account_id: "login-1",
        access,
        credentials: {},
      }),
    );
  });
});
