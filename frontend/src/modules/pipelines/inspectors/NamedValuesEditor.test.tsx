// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ManagedPipelineDefinition } from "../api";
import { InspectorConfigFields } from "./InspectorConfigForm";
import { NamedValuesEditor } from "./NamedValuesEditor";
import { PipelineStepContext, triggerPayloadFields } from "./pipelineStepContext";

const definition = {
  id: "def-1",
  project_id: "project-1",
  nodes: [],
  triggers: [
    {
      trigger_type: "webhook",
      config: {
        payload_schema: {
          type: "object",
          properties: {
            video_id: { type: "string" },
            espn_event_id: { type: "string" },
            game: { type: "object", properties: { season: { type: "integer" } } },
          },
        },
      },
    },
    { trigger_type: "manual", config: {} },
  ],
} as unknown as ManagedPipelineDefinition;

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function render(node: React.ReactNode) {
  await act(async () =>
    root.render(
      <PipelineStepContext.Provider value={{ definition, nodeKey: "predict" }}>
        {node}
      </PipelineStepContext.Provider>,
    ),
  );
}

function setInput(element: HTMLInputElement | HTMLSelectElement, value: string) {
  const proto =
    element instanceof HTMLSelectElement
      ? HTMLSelectElement.prototype
      : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(element, value);
  element.dispatchEvent(new Event(element instanceof HTMLSelectElement ? "change" : "input", { bubbles: true }));
}

describe("triggerPayloadFields", () => {
  it("lists webhook payload fields, flattening nested objects", () => {
    expect(triggerPayloadFields(definition)).toEqual([
      "espn_event_id",
      "game.season",
      "video_id",
    ]);
  });
});

describe("NamedValuesEditor", () => {
  it("shows a trigger-bound parameter as a trigger field, not JSON", async () => {
    await render(
      <NamedValuesEditor emptyText="No values"
        value={{ game_id: { $trigger: "espn_event_id" }, threshold: 0.5 }}
        onChange={vi.fn()}
      />,
    );
    expect(host.textContent).not.toContain("$trigger");
    const selects = [...host.querySelectorAll("select")];
    expect(selects.map((select) => select.value)).toEqual([
      "trigger",
      "espn_event_id",
      "number",
    ]);
    const names = [...host.querySelectorAll<HTMLInputElement>('input[aria-label="Value name"]')];
    expect(names.map((input) => input.value)).toEqual(["game_id", "threshold"]);
  });

  it("binds a new parameter to a trigger field and emits the binding", async () => {
    const onChange = vi.fn();
    await render(<NamedValuesEditor emptyText="No values" value={undefined} onChange={onChange} />);
    const add = [...host.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("Add value"),
    )!;
    await act(async () => add.click());
    await act(async () =>
      setInput(host.querySelector<HTMLInputElement>('input[aria-label="Value name"]')!, "game_id"),
    );
    const kind = host.querySelector<HTMLSelectElement>("select")!;
    await act(async () => setInput(kind, "trigger"));
    expect(onChange).toHaveBeenLastCalledWith({ game_id: { $trigger: "espn_event_id" } });
    const field = host.querySelectorAll<HTMLSelectElement>("select")[1];
    await act(async () => setInput(field, "video_id"));
    expect(onChange).toHaveBeenLastCalledWith({ game_id: { $trigger: "video_id" } });
  });

  it("flags the name the pipeline sets itself", async () => {
    await render(
      <NamedValuesEditor
        emptyText="No values"
        reservedNames={["managed_pipeline_run_node_id"]}
        value={{ managed_pipeline_run_node_id: "x" }}
        onChange={vi.fn()}
      />,
    );
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(
      "The pipeline sets this value itself.",
    );
  });
});

describe("InspectorConfigFields trigger bindings", () => {
  it("shows a plain setting saved as a binding and lets it become fixed", async () => {
    const onChange = vi.fn();
    await render(
      <InspectorConfigFields
        schema={{
          type: "object",
          properties: { label: { type: "string", title: "Label" } },
        }}
        value={{ label: { $trigger: "video_id" } }}
        onChange={onChange}
        projectId="project-1"
      />,
    );
    expect(host.textContent).not.toContain("$trigger");
    expect(host.querySelector("select")?.value).toBe("video_id");
    const fixed = [...host.querySelectorAll('[role="radio"]')].find(
      (radio) => radio.textContent === "Fixed value",
    ) as HTMLButtonElement;
    await act(async () => fixed.click());
    expect(onChange).toHaveBeenCalledWith("label", undefined);
  });
});
