// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
} from "../api";

import { InspectorConfigEditor } from "./InspectorConfigEditor";
import {
  FooterSavesContext,
  type FooterSaveAction,
} from "./inspectorFooterSaveContext";

const mocks = vi.hoisted(() => ({ update: vi.fn() }));

vi.mock("@/modules/pipelines/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/modules/pipelines/api")>()),
  updateManagedPipelineDefinition: mocks.update,
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const nodeType = {
  key: "agent_task",
  draft_config_schema: {
    type: "object",
    properties: { instructions: { type: "string", title: "Instructions" } },
  },
} as unknown as ManagedPipelineNodeTypeDefinition;

function stepNode(config: Record<string, unknown>): ManagedPipelineNodeRead {
  return {
    node_key: "summarize",
    node_type: "agent_task",
    display_name: "Summarize",
    config,
    dependencies: [],
    position: {},
    enabled: true,
  } as unknown as ManagedPipelineNodeRead;
}

function pipeline(node: ManagedPipelineNodeRead): ManagedPipelineDefinition {
  return {
    id: "def-1",
    project_id: "p1",
    nodes: [node],
  } as unknown as ManagedPipelineDefinition;
}

let host: HTMLDivElement;
let root: Root;
let footer: Map<string, FooterSaveAction>;
const footerContext = {
  get actions() {
    return Array.from(footer.values());
  },
  register: (action: FooterSaveAction) => footer.set(action.id, action),
  unregister: (id: string) => footer.delete(id),
};

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  footer = new Map();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.clearAllMocks();
});

async function render(node: ManagedPipelineNodeRead) {
  await act(async () =>
    root.render(
      <FooterSavesContext.Provider value={footerContext}>
        <InspectorConfigEditor
          definition={pipeline(node)}
          node={node}
          nodeTypeDefinition={nodeType}
          onDefinitionUpdated={vi.fn()}
          title="Task settings"
        />
      </FooterSavesContext.Provider>,
    ),
  );
}

function settingsSave(): FooterSaveAction {
  const action = footer.get("step-settings");
  if (!action) throw new Error("No settings save registered");
  return action;
}

describe("InspectorConfigEditor and the step folder", () => {
  it("stays clean when the step's folder is saved from its own picker", async () => {
    await render(stepNode({ instructions: "Summarize it" }));

    await render(
      stepNode({ instructions: "Summarize it", output_folder_id: "asana-id" }),
    );

    expect(settingsSave().dirty).toBe(false);
  });

  it("keeps the step's saved folder when settings are saved", async () => {
    await render(stepNode({ instructions: "Summarize it" }));
    await render(
      stepNode({ instructions: "Summarize it", output_folder_id: "asana-id" }),
    );
    const input = host.querySelector("textarea, input") as
      | HTMLInputElement
      | HTMLTextAreaElement;
    const setValue = Object.getOwnPropertyDescriptor(
      Object.getPrototypeOf(input),
      "value",
    )!.set!;
    await act(async () => {
      setValue.call(input, "Summarize it briefly");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    mocks.update.mockResolvedValue(pipeline(stepNode({})));

    await act(async () => settingsSave().save());

    expect(mocks.update).toHaveBeenCalledWith("def-1", {
      nodes: [
        expect.objectContaining({
          config: {
            instructions: "Summarize it briefly",
            output_folder_id: "asana-id",
          },
        }),
      ],
    });
  });
});
