import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineTriggerRead,
} from "@/modules/pipelines/api";

import {
  cleanTriggerInputs,
  initialTriggerInputs,
  missingRequiredInputs,
  triggerInputForms,
} from "./workflowTriggerInputs";

const GAME_SCHEMA = {
  type: "object",
  properties: {
    video_id: { type: "string", format: "uuid" },
    espn_event_id: { type: "string" },
    league: { type: "string", enum: ["mens", "womens"], default: "mens" },
    overtime: { type: "boolean" },
    period_count: { type: "integer" },
  },
  required: ["video_id", "espn_event_id", "league"],
};

function trigger(
  overrides: Partial<ManagedPipelineTriggerRead> = {},
): ManagedPipelineTriggerRead {
  return {
    id: "trigger-1",
    definition_id: "definition-1",
    project_id: "project-1",
    trigger_key: "game_uploaded",
    trigger_type: "webhook",
    display_name: "Game uploaded",
    config: { payload_schema: GAME_SCHEMA },
    enabled: true,
    last_fire_at: null,
    next_fire_at: null,
    created_at: "2026-10-21T00:00:00Z",
    updated_at: "2026-10-21T00:00:00Z",
    ...overrides,
  };
}

const MARKERS_NODE = {
  node_key: "publish_markers",
  node_type: "video_markers",
  config: { video_id: { $trigger: "video_id" }, label: "Possession" },
} as unknown as ManagedPipelineNodeRead;

const MARKERS_TYPE = {
  key: "video_markers",
  draft_config_schema: {
    type: "object",
    properties: { video_id: { type: "string", "x-lodge-picker": "video" } },
  },
} as unknown as ManagedPipelineNodeTypeDefinition;

const resolveMarkers = (node: ManagedPipelineNodeRead) =>
  node.node_type === "video_markers" ? MARKERS_TYPE : null;

describe("triggerInputForms", () => {
  it("offers only enabled webhook triggers that declare their inputs", () => {
    const forms = triggerInputForms(
      [
        trigger(),
        trigger({ id: "t2", enabled: false }),
        trigger({ id: "t3", trigger_type: "manual" }),
        trigger({ id: "t4", config: {} }),
      ],
      [],
      () => null,
    );

    expect(forms.map((form) => form.trigger.id)).toEqual(["trigger-1"]);
  });

  it("asks for required fields first, then optional ones alphabetically", () => {
    const [form] = triggerInputForms([trigger()], [], () => null);

    expect(Object.keys(form.schema.properties ?? {})).toEqual([
      "video_id",
      "espn_event_id",
      "league",
      "overtime",
      "period_count",
    ]);
  });

  it("gives a field the picker of the node setting it is bound into", () => {
    const [form] = triggerInputForms([trigger()], [MARKERS_NODE], resolveMarkers);

    expect(form.schema.properties?.video_id["x-lodge-picker"]).toBe("video");
    expect(form.schema.properties?.espn_event_id["x-lodge-picker"]).toBeUndefined();
  });

  it("keeps a picker the trigger schema declares itself", () => {
    const schema = {
      ...GAME_SCHEMA,
      properties: {
        ...GAME_SCHEMA.properties,
        espn_event_id: { type: "string", "x-lodge-picker": "entity_type" },
      },
    };

    const [form] = triggerInputForms(
      [trigger({ config: { payload_schema: schema } })],
      [],
      () => null,
    );

    expect(form.schema.properties?.espn_event_id["x-lodge-picker"]).toBe("entity_type");
  });

  it("names required fields the form cannot express instead of dropping them", () => {
    const schema = {
      type: "object",
      properties: {
        video_id: { type: "string" },
        roster: { type: "object" },
        notes: { type: "object" },
      },
      required: ["video_id", "roster"],
    };

    const [form] = triggerInputForms(
      [trigger({ config: { payload_schema: schema } })],
      [],
      () => null,
    );

    expect(Object.keys(form.schema.properties ?? {})).toEqual(["video_id"]);
    expect(form.schema.required).toEqual(["video_id"]);
    expect(form.unsupportedRequired).toEqual(["roster"]);
  });
});

describe("trigger input values", () => {
  const [form] = triggerInputForms([trigger()], [], () => null);

  it("starts from schema defaults so a shown choice is also sent", () => {
    expect(initialTriggerInputs(form.schema)).toEqual({ league: "mens" });
  });

  it("treats cleared fields as absent", () => {
    expect(
      cleanTriggerInputs({
        video_id: "v1",
        espn_event_id: "",
        overtime: false,
        period_count: undefined,
      }),
    ).toEqual({ video_id: "v1", overtime: false });
  });

  it("lists required fields still empty", () => {
    expect(
      missingRequiredInputs(form.schema, { video_id: "v1", espn_event_id: "", league: "mens" }),
    ).toEqual(["espn_event_id"]);
  });
});
