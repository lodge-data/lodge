import { describe, expect, it } from "vitest";

import {
  isOfferedInSlack,
  operationFormFromSummary,
  operationPayloadFromForm,
  RUN_BINDING_FIELDS,
  SLACK_FORM_KEY,
  withSlackOffer,
} from "./operationFormUtils";
import type { OperationTypeSummary } from "./types";

function roundTrip(state: unknown): unknown {
  const summary: OperationTypeSummary = {
    id: "op-1",
    name: "run_evaluation",
    display_name: "Run evaluation",
    status: "active",
    allowed_source_states: [],
    resulting_state: null,
    execution_adapter: "function",
    parameter_schema: {
      type: "object",
      properties: { next_state: { type: ["string", "null"] } },
    },
    effect_schema: {
      version: 1,
      effects: [{ kind: "update_entity_state", entity_ref: "target", state }],
    } as OperationTypeSummary["effect_schema"],
  };
  const payload = operationPayloadFromForm(
    operationFormFromSummary(summary),
    "decision_episode",
    "project-1",
  );
  return (payload.effect_schema as { effects: Array<{ state?: unknown }> }).effects[0].state;
}

describe("operation effect state", () => {
  it("keeps a literal state", () => {
    expect(roundTrip("awaiting_signature")).toBe("awaiting_signature");
  });

  it("keeps a state bound to a run output through an edit", () => {
    expect(roundTrip({ parameter: "next_state" })).toEqual({ parameter: "next_state" });
  });

  it("keeps a state bound to a target property through an edit", () => {
    expect(roundTrip({ target_property: "requested_state" })).toEqual({
      target_property: "requested_state",
    });
  });
});

function roundTripEffect(effect: Record<string, unknown>): Record<string, unknown> {
  const summary: OperationTypeSummary = {
    id: "op-2",
    name: "sign_decision",
    display_name: "Sign decision",
    status: "active",
    allowed_source_states: [],
    resulting_state: null,
    execution_adapter: "noop",
    parameter_schema: { type: "object", properties: {} },
    effect_schema: {
      version: 1,
      effects: [effect],
    } as OperationTypeSummary["effect_schema"],
  };
  const payload = operationPayloadFromForm(
    operationFormFromSummary(summary),
    "decision_episode",
    "project-1",
  );
  return (payload.effect_schema as { effects: Array<Record<string, unknown>> }).effects[0];
}

describe("operation effect run bindings", () => {
  it("keeps every run field bound to a property through an edit", () => {
    const properties = Object.fromEntries(
      RUN_BINDING_FIELDS.map((field) => [`recorded_${field}`, { run: field }]),
    );
    expect(
      roundTripEffect({ kind: "update_target_properties", properties }).properties,
    ).toEqual(properties);
  });

  it("keeps a run-bound signature alongside other bindings", () => {
    const properties = {
      signed_by: { run: "approved_by" },
      signed_at: { run: "approved_at" },
      decision_note: { value: "run.approved_by is the signer" },
    };
    expect(
      roundTripEffect({ kind: "update_target_properties", properties }).properties,
    ).toEqual(properties);
  });

  it("keeps a run-bound canonical name through an edit", () => {
    expect(
      roundTripEffect({
        kind: "create_entity",
        entity_type: "signature",
        canonical_name: { run: "id" },
      }).canonical_name,
    ).toEqual({ run: "id" });
  });

  it("treats an unknown run field as literal text, not a binding", () => {
    expect(
      roundTripEffect({
        kind: "create_entity",
        entity_type: "signature",
        canonical_name: { value: "run.status" },
      }).canonical_name,
    ).toEqual({ value: "run.status" });
  });
});

describe("steps the editor cannot edit field by field", () => {
  it("saves a related-record upsert with item run bindings unchanged", () => {
    const upsert = {
      kind: "upsert_related_entities",
      ref: "volunteers",
      entity_type: "person",
      items: { parameter: "people" },
      match_on: ["email"],
      properties: {
        email: { item_field: "email" },
        signed_up_by: { run: "executed_by_name" },
        signed_up_at: { now: true },
        signed_up_in: { operation_run_id: true },
      },
      relationship_type: "volunteers_at",
    };

    expect(roundTripEffect(upsert)).toEqual(upsert);
  });

  it("saves a property swap unchanged next to an edited step", () => {
    const swap = { kind: "swap_entity_properties", properties: ["home", "away"] };
    const summary: OperationTypeSummary = {
      id: "op-3",
      name: "swap_sides",
      display_name: "Swap sides",
      status: "active",
      allowed_source_states: [],
      resulting_state: null,
      execution_adapter: "noop",
      parameter_schema: { type: "object", properties: {} },
      effect_schema: {
        version: 1,
        effects: [
          swap,
          { kind: "update_target_properties", properties: { note: "swapped" } },
        ],
      } as OperationTypeSummary["effect_schema"],
    };
    const form = operationFormFromSummary(summary);
    expect(form.effects[0].preserved).toEqual(swap);
    expect(form.effects[1].preserved).toBeUndefined();

    const payload = operationPayloadFromForm(form, "game", "project-1");
    const effects = (payload.effect_schema as { effects: unknown[] }).effects;
    expect(effects[0]).toEqual(swap);
    // The editable step still goes through the editor, which spells a fixed
    // value out as {"value": ...}.
    expect(effects[1]).toEqual({
      kind: "update_target_properties",
      properties: { note: { value: "swapped" } },
    });
  });

  it.each([
    [
      "records left out of a list",
      {
        kind: "update_entity_state",
        entity_ref: "linked_all:has_bid",
        state: "rejected",
        exclude_refs: ["param:winner"],
      },
    ],
    [
      "a starting state on a new record",
      { kind: "create_entity", entity_type: "ticket", canonical_name: "New", state: "open" },
    ],
  ])("keeps a step with %s whole", (_label, effect) => {
    const summary: OperationTypeSummary = {
      id: "op-4",
      name: "settle",
      display_name: "Settle",
      status: "active",
      allowed_source_states: [],
      resulting_state: null,
      execution_adapter: "noop",
      parameter_schema: { type: "object", properties: {} },
      effect_schema: { version: 1, effects: [effect] } as OperationTypeSummary["effect_schema"],
    };
    const form = operationFormFromSummary(summary);
    expect(form.effects[0].preserved).toEqual(effect);

    const payload = operationPayloadFromForm(form, "bid", "project-1");
    expect((payload.effect_schema as { effects: unknown[] }).effects).toEqual([effect]);
  });
});

describe("offering an action in Slack", () => {
  const setting = { label: "Log a visit", ask: [{ name: "note" }] };
  const form = operationFormFromSummary({
    id: "op-5",
    name: "log_visit",
    display_name: "Log visit",
    status: "active",
    allowed_source_states: [],
    resulting_state: null,
    execution_adapter: "noop",
    parameter_schema: {
      type: "object",
      properties: { note: { type: "string" } },
      [SLACK_FORM_KEY]: setting,
    },
  });
  const saved = (value: typeof form) =>
    operationPayloadFromForm(value, "home", "project-1").parameter_schema;

  it("keeps a form set up elsewhere when the action is edited", () => {
    expect(isOfferedInSlack(form)).toBe(true);
    expect(saved(withSlackOffer(form, true))[SLACK_FORM_KEY]).toEqual(setting);
  });

  it("removes the setting when turned off, and starts with every input when turned on", () => {
    const off = withSlackOffer(form, false);
    expect(isOfferedInSlack(off)).toBe(false);
    expect(saved(off)).not.toHaveProperty(SLACK_FORM_KEY);
    expect(saved(withSlackOffer(off, true))[SLACK_FORM_KEY]).toEqual({});
  });
});
