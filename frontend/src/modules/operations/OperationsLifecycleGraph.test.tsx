import { createElement, type ComponentType } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { LifecycleGraphNodeData } from "./operationsLifecycleGraphModel";
import type { OperationalModel, RuntimeObject } from "./types";

vi.mock("@xyflow/react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@xyflow/react")>()),
  Handle: () => null,
  ReactFlow: ({
    nodes,
    nodeTypes,
  }: {
    nodes: { id: string; data: LifecycleGraphNodeData }[];
    nodeTypes: { lifecycle: ComponentType<{ data: LifecycleGraphNodeData }> };
  }) =>
    nodes.map((node) =>
      createElement(nodeTypes.lifecycle, { key: node.id, data: node.data }),
    ),
}));

import { OperationsLifecycleGraph } from "./OperationsLifecycleGraph";

const model = {
  objects: [
    {
      name: "evidence",
      states: [
        { name: "new", display_name: "Not yet extracted", terminal: false },
        { name: "done", display_name: "Facts extracted", terminal: true },
      ],
    },
  ],
  actions: [
    {
      name: "extract",
      display_name: "Extract evidence",
      target_entity_type: "evidence",
      status: "active",
      resulting_state: "done",
      allowed_source_states: ["new"],
    },
  ],
} as OperationalModel;

function render(statuses: string[]) {
  return renderToStaticMarkup(
    <OperationsLifecycleGraph
      model={model}
      entityType="evidence"
      objects={statuses.map(
        (status) =>
          ({
            latest_operation: { operation_name: "extract", status },
          }) as RuntimeObject,
      )}
      focus={null}
      onFocus={() => undefined}
    />,
  );
}

describe("lifecycle action activity labels", () => {
  it("labels four approval requests as awaiting approval", () => {
    const html = render(Array(4).fill("pending_approval"));
    expect(html).toContain("4 awaiting approval");
    expect(html).not.toContain("running");
  });

  it("reports every status in a mixed group through the accessible label", () => {
    expect(
      render([
        "pending_approval",
        "pending_output_review",
        "executing",
        "approved",
        "draft",
      ]),
    ).toContain(
      'aria-label="Extract evidence · 1 awaiting approval · 1 awaiting output review · 1 running · 1 ready to run · 1 draft"',
    );
  });

  it("shows no running count after terminal outcomes", () => {
    const html = render(["succeeded", "failed", "cancelled"]);
    expect(html).toContain("Moves object state");
    expect(html).not.toContain("awaiting approval");
    expect(html).not.toContain("running");
  });
});
