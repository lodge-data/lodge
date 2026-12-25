import { describe, expect, it } from "vitest";

import { interpolateMessage, type MessageValues } from "@/lib/i18n/catalog";

import {
  computedValuesByProperty,
  describeChangedInput,
  producerLabel,
  staleReason,
  type ComputedValue,
  type ComputedValueChangedInput,
} from "./computedValuesModel";

const i18nT = (message: string, values?: MessageValues) => interpolateMessage(message, values);

function input(overrides: Partial<ComputedValueChangedInput> = {}): ComputedValueChangedInput {
  return {
    entity_id: "e1",
    entity_name: "Condition 11",
    entity_type: "permit_condition",
    change: "properties_changed",
    properties: ["limit_dba"],
    restricted_property_count: 0,
    changed_at: "2026-08-02T09:00:00+00:00",
    ...overrides,
  };
}

function value(overrides: Partial<ComputedValue> = {}): ComputedValue {
  return {
    property_name: "boundary_noise",
    computed_at: "2026-07-14T10:00:00+00:00",
    producer: {
      kind: "operation_run",
      run_id: "r1",
      node_key: null,
      source_kind: "ontology_operation",
      source_id: "r1",
    },
    inputs_recorded: true,
    input_count: 2,
    stale: true,
    changed_inputs: [input()],
    rerun: {
      kind: "operation_run",
      operation_type_id: "o1",
      operation_type_name: "model_noise",
      operation_type_label: "Model boundary noise",
      target_entity_id: "t1",
      parameters: {},
    },
    ...overrides,
  };
}

describe("computed value wording", () => {
  it("names the input and its changed properties as labels", () => {
    expect(staleReason(value(), i18nT)).toBe("Stale since Condition 11: Limit dba changed");
  });

  it("joins several inputs and counts restricted fields", () => {
    const stale = value({
      changed_inputs: [
        input(),
        input({ entity_name: "Layout", properties: [], restricted_property_count: 2 }),
      ],
    });
    expect(staleReason(stale, i18nT)).toBe(
      "Stale since Condition 11: Limit dba; Layout: 2 restricted fields changed",
    );
    expect(
      describeChangedInput(input({ restricted_property_count: 1 }), i18nT),
    ).toBe("Condition 11: Limit dba and 1 restricted field");
  });

  it("never names an input the reader cannot see", () => {
    expect(
      describeChangedInput(
        input({ change: "unavailable", entity_name: null, properties: [] }),
        i18nT,
      ),
    ).toBe("an input that is no longer available");
    expect(describeChangedInput(input({ change: "valid_time_changed" }), i18nT)).toBe(
      "Condition 11: dates",
    );
  });

  it("says who computed the value", () => {
    expect(producerLabel(value(), i18nT)).toBe("Computed by Model boundary noise");
    expect(
      producerLabel(
        value({
          producer: { ...value().producer, kind: "pipeline_run", node_key: "write" },
          rerun: { kind: "pipeline_run", definition_id: "d1", node_key: "write" },
        }),
        i18nT,
      ),
    ).toBe("Computed by a pipeline");
  });

  it("keys values by property", () => {
    const map = computedValuesByProperty({ entity_id: "t1", values: [value()], stale_count: 1 });
    expect(map.get("boundary_noise")?.stale).toBe(true);
    expect(computedValuesByProperty(null).size).toBe(0);
  });
});
