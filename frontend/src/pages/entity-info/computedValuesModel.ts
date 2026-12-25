import type { MessageValues } from "@/lib/i18n/catalog";

import { readableLabel } from "./entityFactsModel";

/** Computed property values as the record page reads them from
 *  `GET /ontology/entities/{id}/computed-values`. */

export interface ComputedValueChangedInput {
  /** Null, with name and type, when the input is gone, archived, or not readable by the viewer. */
  entity_id: string | null;
  entity_name: string | null;
  entity_type: string | null;
  change: "properties_changed" | "valid_time_changed" | "unavailable";
  properties: string[];
  restricted_property_count: number;
  changed_at: string | null;
}

export type ComputedValueRerun =
  | {
      kind: "operation_run";
      operation_type_id: string;
      operation_type_name: string;
      operation_type_label: string;
      target_entity_id: string;
      parameters?: Record<string, unknown>;
    }
  | { kind: "pipeline_run"; definition_id: string; node_key: string };

export interface ComputedValue {
  property_name: string;
  computed_at: string | null;
  producer: {
    kind: "operation_run" | "pipeline_run";
    run_id: string;
    node_key: string | null;
    source_kind: string;
    source_id: string;
  };
  inputs_recorded: boolean;
  input_count: number;
  stale: boolean;
  changed_inputs: ComputedValueChangedInput[];
  rerun: ComputedValueRerun | null;
}

export interface EntityComputedValues {
  entity_id: string;
  values: ComputedValue[];
  stale_count: number;
}

export type Translate = (message: string, values?: MessageValues) => string;

/** Values keyed by the property they computed. */
export function computedValuesByProperty(
  response: EntityComputedValues | null,
): ReadonlyMap<string, ComputedValue> {
  return new Map((response?.values ?? []).map((value) => [value.property_name, value]));
}

/** One input change as a reader says it: "Wheel radius: value". */
export function describeChangedInput(input: ComputedValueChangedInput, i18nT: Translate): string {
  if (input.change === "unavailable") return i18nT("an input that is no longer available");
  const name = input.entity_name ?? i18nT("an input");
  if (input.change === "valid_time_changed") return i18nT("{name}: dates", { name });
  const named = input.properties.map(readableLabel).join(", ");
  const hidden = input.restricted_property_count;
  if (named && hidden > 0)
    return i18nT("{name}: {properties} and {count, plural, one {# restricted field} other {# restricted fields}}", {
      name,
      properties: named,
      count: hidden,
    });
  if (named) return i18nT("{name}: {properties}", { name, properties: named });
  return i18nT("{name}: {count, plural, one {# restricted field} other {# restricted fields}}", {
    name,
    count: hidden,
  });
}

/** "Stale since Wheel radius: value changed", naming every changed input. */
export function staleReason(value: ComputedValue, i18nT: Translate): string {
  return i18nT("Stale since {inputs} changed", {
    inputs: value.changed_inputs.map((input) => describeChangedInput(input, i18nT)).join("; "),
  });
}

/** Who computed the value, in the record's words. */
export function producerLabel(value: ComputedValue, i18nT: Translate): string {
  if (value.rerun?.kind === "operation_run")
    return i18nT("Computed by {operation}", { operation: value.rerun.operation_type_label });
  if (value.producer.kind === "pipeline_run") return i18nT("Computed by a pipeline");
  return i18nT("Computed by an operation");
}
