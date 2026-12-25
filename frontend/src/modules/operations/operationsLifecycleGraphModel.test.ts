import { describe, expect, it } from "vitest";

import { buildLifecycleGraph } from "./operationsLifecycleGraphModel";
import type { ActionNode, OperationalModel, RuntimeObject } from "./types";

const STATES = [
  { name: "new", display_name: "New", terminal: false },
  { name: "working", display_name: "Working", terminal: false },
  { name: "done", display_name: "Done", terminal: true },
];

const START: ActionNode = {
  id: "start-id",
  name: "start_work",
  display_name: "Start work",
  description: null,
  target_entity_type: "job",
  parameter_schema: {},
  allowed_source_states: ["new"],
  resulting_state: "working",
  approval_policy: {},
  side_effect_kind: "none",
  execution_adapter: "function",
  adapter_config: { function_id: "function-id" },
  effect_schema: {},
  status: "active",
  requires_approval: false,
  effects: [],
};

const MODEL: OperationalModel = {
  objects: [
    {
      name: "job",
      display_name: "Job",
      icon: null,
      stratum: "operational",
      enabled: true,
      states: STATES,
    },
  ],
  world_types: [],
  actions: [START],
  edges: [],
};

describe("operations lifecycle graph", () => {
  it("connects configured states through their actions", () => {
    const graph = buildLifecycleGraph(MODEL, "job", [], null, () => undefined);
    expect(graph.nodes.map((node) => node.id)).toEqual([
      "state:new",
      "state:working",
      "state:done",
      "action:start_work",
    ]);
    expect(graph.edges.map((edge) => [edge.source, edge.target])).toEqual([
      ["state:new", "action:start_work"],
      ["action:start_work", "state:working"],
    ]);
  });

  it("marks a running action from live object activity", () => {
    const runtimeObject = {
      latest_operation: {
        operation_name: "start_work",
        status: "executing",
      },
    } as RuntimeObject;
    const graph = buildLifecycleGraph(
      MODEL,
      "job",
      [runtimeObject],
      { kind: "action", name: "start_work" },
      () => undefined,
    );
    const action = graph.nodes.find((node) => node.id === "action:start_work");
    expect(action?.data.activity).toEqual([{ status: "executing", count: 1 }]);
    expect(action?.data.selected).toBe(true);
  });

  it("keeps approval waits, output review, execution, and ready actions separate", () => {
    const statuses = [
      "pending_approval",
      "pending_approval",
      "pending_output_review",
      "executing",
      "approved",
      "draft",
      "succeeded",
      "failed",
      "cancelled",
    ];
    const objects = statuses.map(
      (status) =>
        ({
          latest_operation: { operation_name: "start_work", status },
        }) as RuntimeObject,
    );
    const graph = buildLifecycleGraph(
      MODEL,
      "job",
      objects,
      null,
      () => undefined,
    );
    expect(
      graph.nodes.find((node) => node.id === "action:start_work")?.data
        .activity,
    ).toEqual([
      { status: "pending_approval", count: 2 },
      { status: "pending_output_review", count: 1 },
      { status: "executing", count: 1 },
      { status: "approved", count: 1 },
      { status: "draft", count: 1 },
    ]);
  });

  it("does not draw actions that leave an object in the same lifecycle state", () => {
    const noTransition: ActionNode = {
      ...START,
      id: "draft-id",
      name: "draft",
      display_name: "Draft",
      allowed_source_states: [],
      resulting_state: null,
    };
    const graph = buildLifecycleGraph(
      { ...MODEL, actions: [START, noTransition] },
      "job",
      [],
      null,
      () => undefined,
    );

    expect(graph.nodes.some((node) => node.id === "action:draft")).toBe(false);
    expect(graph.edges.some((edge) => edge.id.includes("draft"))).toBe(false);
  });

  it("returns no graph for a type outside the operational model", () => {
    expect(
      buildLifecycleGraph(MODEL, "missing", [], null, () => undefined),
    ).toEqual({ nodes: [], edges: [] });
  });
});
