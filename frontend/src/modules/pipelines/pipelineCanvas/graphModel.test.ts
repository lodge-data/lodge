import { describe, expect, it, vi } from "vitest";

import type {
  ManagedPipelineNodeRead,
  ManagedPipelineTriggerRead,
} from "../api";
import { buildGraph } from "./graphModel";

const timestamp = "2026-07-13T00:00:00Z";

function node(
  nodeKey: string,
  options?: { nodeType?: string; config?: Record<string, unknown> },
): ManagedPipelineNodeRead {
  return {
    id: `${nodeKey}-id`,
    definition_id: "definition-id",
    project_id: "project-id",
    node_key: nodeKey,
    node_type: options?.nodeType ?? "agent_run",
    display_name: nodeKey,
    config: options?.config ?? {},
    dependencies: [],
    position: {},
    enabled: true,
    created_at: timestamp,
    updated_at: timestamp,
  };
}

function trigger(
  config: Record<string, unknown>,
  enabled = true,
  triggerType = "manual",
): ManagedPipelineTriggerRead {
  return {
    id: "trigger-id",
    definition_id: "definition-id",
    project_id: "project-id",
    trigger_key: "manual",
    trigger_type: triggerType,
    display_name: "Trigger",
    config,
    enabled,
    last_fire_at: null,
    next_fire_at: null,
    created_at: timestamp,
    updated_at: timestamp,
  };
}

function graph(config: Record<string, unknown>, enabled = true) {
  return buildGraph({
    projectId: "project-id",
    orderedNodes: [node("first"), node("second")],
    triggers: [trigger(config, enabled)],
    graphNodesByKey: new Map(),
    runNodesByKey: new Map(),
    connectorsById: new Map(),
    nodeTypes: [],
    transforms: [],
    onSelect: vi.fn(),
  });
}

describe("pipeline trigger graph", () => {
  it("uses explicit trigger targets and canvas position", () => {
    const result = graph({
      target_node_keys: ["second"],
      canvas_position: { x: 40, y: 80 },
    });

    expect(
      result.nodes.find((item) => item.id === "trigger:trigger-id"),
    ).toMatchObject({
      position: { x: 40, y: 80 },
      draggable: true,
      connectable: true,
    });
    expect(result.edges.map((edge) => [edge.source, edge.target])).toEqual([
      ["trigger:trigger-id", "second"],
    ]);
  });

  it("connects one trigger to an explicit set of start roots", () => {
    const result = graph({ start_node_keys: ["first", "second"] });

    expect(result.edges.map((edge) => edge.target)).toEqual([
      "first",
      "second",
    ]);
  });

  it.each(["start_node_keys", "target_node_keys"])(
    "keeps a disabled trigger visible and draws an empty %s as the whole pipeline",
    (field) => {
      // An empty scope runs every step at run time, so it must not look like
      // a condition that starts nothing.
      const result = graph({ [field]: [] }, false);

      expect(
        result.nodes.some((item) => item.id === "trigger:trigger-id"),
      ).toBe(true);
      expect(result.edges.map((edge) => edge.target)).toEqual([
        "first",
        "second",
      ]);
    },
  );

  it("connects an unscoped manual trigger to every independent root", () => {
    const result = graph({});

    expect(result.edges.map((edge) => edge.target)).toEqual([
      "first",
      "second",
    ]);
  });

  it.each(["connector_completion", "connector_event", "stream", "interval", "cron"])(
    "connects each %s trigger only to its connector root",
    (kind) => {
      const first = node("games", {
        nodeType: "connector_sync",
        config: { connector_id: "games-connector" },
      });
      const second = node("players", {
        nodeType: "connector_sync",
        config: { connector_id: "players-connector" },
      });
      const result = buildGraph({
        projectId: "project-id",
        orderedNodes: [first, second],
        triggers: [trigger({ connector_id: "games-connector" }, true, kind)],
        graphNodesByKey: new Map(),
        runNodesByKey: new Map(),
        connectorsById: new Map(),
        nodeTypes: [],
        transforms: [],
        onSelect: vi.fn(),
      });

      expect(result.edges.map((edge) => [edge.source, edge.target])).toEqual([
        ["trigger:trigger-id", "games"],
      ]);
    },
  );
});

it("keeps automatic trigger positions compact and separate", () => {
  const steps = Array.from({ length: 8 }, (_, index) =>
    node(`step-${index}`, {
      nodeType: "connector_sync",
      config: { connector_id: `source-${index}` },
    }),
  );
  const triggers = steps.flatMap((_, index) =>
    ["interval", "connector_completion"].map((kind) => ({
      ...trigger({ connector_id: `source-${index}` }, true, kind),
      id: `${kind}-${index}`,
    })),
  );
  const result = buildGraph({
    projectId: "project",
    orderedNodes: steps,
    triggers,
    graphNodesByKey: new Map(),
    runNodesByKey: new Map(),
    connectorsById: new Map(),
    nodeTypes: [],
    transforms: [],
    onSelect: vi.fn(),
  });
  const starts = result.nodes.filter((item) => item.id.startsWith("trigger:"));
  const columns = new Set(starts.map((item) => item.position.x));
  expect(columns.size).toBe(1);
  expect(
    new Set(starts.map((item) => `${item.position.x}:${item.position.y}`)).size,
  ).toBe(starts.length);
  expect(starts).toHaveLength(16);
  expect(result.edges).toHaveLength(16);
});

it("gives every start condition its own node, even when they start the same steps", () => {
  const result = buildGraph({
    projectId: "project",
    orderedNodes: [node("a"), node("b")],
    triggers: [
      {
        ...trigger({
          start_node_keys: ["a", "b"],
          canvas_position: { x: 500, y: 0 },
        }),
        id: "manual",
      },
      {
        ...trigger(
          { start_node_keys: ["b", "a"], canvas_position: { x: 500, y: 0 } },
          false,
          "interval",
        ),
        id: "schedule",
      },
      {
        ...trigger(
          { start_node_keys: ["a"], canvas_position: { x: 500, y: 0 } },
          true,
          "connector_completion",
        ),
        id: "sync",
      },
    ],
    graphNodesByKey: new Map(),
    runNodesByKey: new Map(),
    connectorsById: new Map(),
    nodeTypes: [],
    transforms: [],
    onSelect: vi.fn(),
  });
  const starts = result.nodes.filter((item) => item.data.trigger);
  expect(starts.map((start) => start.id)).toEqual([
    "trigger:manual",
    "trigger:schedule",
    "trigger:sync",
  ]);
  expect(starts.map((start) => start.data.trigger?.enabled)).toEqual([
    true,
    false,
    true,
  ]);
  // Conditions saved at one spot are stacked, never drawn on top of each other.
  expect(
    new Set(starts.map((start) => `${start.position.x}:${start.position.y}`))
      .size,
  ).toBe(3);
  expect(
    result.edges.map((edge) => [edge.source, edge.target]),
  ).toEqual([
    ["trigger:manual", "a"],
    ["trigger:manual", "b"],
    ["trigger:schedule", "a"],
    ["trigger:schedule", "b"],
    ["trigger:sync", "a"],
  ]);
});
