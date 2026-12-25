import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineNodeRead,
  ManagedPipelineTriggerRead,
} from "@/modules/pipelines/api";
import {
  configForTriggerType,
  newStartCondition,
  setTriggerCanvasPosition,
  specsWithoutTrigger,
  triggerToSpec,
  changeTriggerTarget,
} from "./triggerSpecs";

function trigger(
  triggerKey: string,
  triggerType: string,
): ManagedPipelineTriggerRead {
  return {
    id: `${triggerKey}-id`,
    definition_id: "definition-id",
    project_id: "project-id",
    trigger_key: triggerKey,
    trigger_type: triggerType,
    display_name: triggerKey,
    config: { existing: true },
    enabled: true,
    last_fire_at: null,
    next_fire_at: null,
    created_at: "2026-07-13T00:00:00Z",
    updated_at: "2026-07-13T00:00:00Z",
  };
}

describe("workflow trigger specs", () => {
  it("moves only the dragged condition and keeps the others as they are", () => {
    const manual = trigger("manual", "manual"),
      schedule = trigger("schedule", "interval");
    const result = setTriggerCanvasPosition(
      [manual, schedule],
      `trigger:${schedule.id}`,
      { x: 14, y: 29 },
    );
    expect(result.map((item) => item.config)).toEqual([
      manual.config,
      { existing: true, canvas_position: { x: 14, y: 29 } },
    ]);
    expect(() =>
      setTriggerCanvasPosition([manual], "trigger:missing", { x: 1, y: 2 }),
    ).toThrow("no longer available");
  });

  it("changes the steps of the dragged condition only, even when another starts the same steps", () => {
    const daily = trigger("daily", "cron"),
      weekly = trigger("weekly", "cron");
    daily.config = { start_node_keys: ["one", "two"] };
    weekly.config = { target_node_keys: ["two", "one"] };
    const nodes = ["one", "two"].map((node_key) => ({
      node_key,
      dependencies: [],
    })) as unknown as ManagedPipelineNodeRead[];
    const removed = changeTriggerTarget(
      [daily, weekly],
      nodes,
      `trigger:${daily.id}`,
      "one",
      false,
    );
    expect(removed.map((item) => item.config)).toEqual([
      { start_node_keys: ["two"] },
      { target_node_keys: ["two", "one"] },
    ]);
    const added = changeTriggerTarget(
      [daily, weekly],
      nodes,
      `trigger:${weekly.id}`,
      "three",
      true,
    );
    expect(added.map((item) => item.config)).toEqual([
      { start_node_keys: ["one", "two"] },
      { start_node_keys: ["two", "one", "three"] },
    ]);
  });

  it("refuses to disconnect the last step, which would start the whole pipeline", () => {
    const daily = trigger("daily", "cron");
    daily.config = { start_node_keys: ["one"] };
    const nodes = [{ node_key: "one", dependencies: [] }, {
      node_key: "two",
      dependencies: [{ node_key: "one" }],
    }] as unknown as ManagedPipelineNodeRead[];
    expect(() =>
      changeTriggerTarget([daily], nodes, `trigger:${daily.id}`, "one", false),
    ).toThrow("at least one step");
  });

  it("opens a new daily condition under an unused key with no steps chosen", () => {
    const definition = {
      id: "definition-id",
      project_id: "project-id",
      triggers: [trigger("manual", "manual"), trigger("start", "cron")],
    };
    const created = newStartCondition(definition, { x: 10.4, y: 20.6 });
    expect(created).toMatchObject({
      id: "",
      trigger_key: "start_2",
      trigger_type: "cron",
      enabled: true,
      config: {
        schedule: "0 9 * * *",
        start_node_keys: [],
        canvas_position: { x: 10, y: 21 },
      },
    });
    expect(newStartCondition(definition, null).config).not.toHaveProperty(
      "canvas_position",
    );
  });

  it("removes one condition and keeps every other one unchanged", () => {
    const manual = trigger("manual", "manual"),
      daily = { ...trigger("daily", "cron"), next_fire_at: "2026-11-05T15:00:00Z" },
      weekly = trigger("weekly", "cron");
    expect(specsWithoutTrigger([manual, daily, weekly], "weekly")).toEqual([
      triggerToSpec(manual),
      triggerToSpec(daily),
    ]);
  });

  it("preserves a connector schedule and due time through unrelated canvas edits", () => {
    const existing = {
      ...trigger("connector_schedule", "interval"),
      config: { interval_minutes: 15, connector_id: "connector-id" },
      next_fire_at: "2026-10-22T03:00:00Z",
    };
    const [updated] = setTriggerCanvasPosition(
      [existing],
      `trigger:${existing.id}`,
      { x: 50, y: 60 },
    );
    expect(updated).toMatchObject({
      config: { interval_minutes: 15, connector_id: "connector-id" },
      next_fire_at: existing.next_fire_at,
    });
    expect(triggerToSpec(existing).next_fire_at).toBe(existing.next_fire_at);
  });

  it("configures the existing trigger as a webhook", () => {
    const existing = {
      ...trigger("manual", "manual"),
      config: {
        target_node_keys: ["source"],
        canvas_position: { x: 12, y: 24 },
        system_default: true,
      },
    };

    expect(configForTriggerType(existing, "webhook")).toEqual({
      target_node_keys: ["source"],
      canvas_position: { x: 12, y: 24 },
      payload_schema: {
        type: "object",
        properties: {},
        additionalProperties: true,
      },
      test_payload: {},
      rate_limit_per_minute: 120,
    });
  });

  it("persists a rounded canvas position without changing the condition's identity", () => {
    const existing = {
      ...trigger("manual", "manual"),
      config: { start_node_keys: ["source", "transform"] },
    };
    const positioned = setTriggerCanvasPosition(
      [existing],
      `trigger:${existing.id}`,
      { x: 14.6, y: 29.2 },
    );

    expect(positioned[0]).toMatchObject({
      trigger_key: "manual",
      trigger_type: "manual",
      config: {
        start_node_keys: ["source", "transform"],
        canvas_position: { x: 15, y: 29 },
      },
    });
  });
});
