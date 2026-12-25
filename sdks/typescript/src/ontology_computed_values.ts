import type * as Types from "./ontology_types.js";

/** An input whose value moved after the run that computed a value read it. */
export interface ComputedValueChangedInput {
  /** Null, with name and type, when the input is gone, archived, or not readable by the caller. */
  entityId: string | null;
  entityName: string | null;
  entityType: string | null;
  change: "properties_changed" | "valid_time_changed" | "unavailable";
  /** The changed properties the caller may read. */
  properties: string[];
  /** Changed properties hidden from the caller; they still count toward `stale`. */
  restrictedPropertyCount: number;
  changedAt: string | null;
}

/** How to produce a computed value again. */
export type ComputedValueRerun =
  | {
      kind: "operation_run";
      operationTypeId: string;
      operationTypeName: string;
      operationTypeLabel: string;
      targetEntityId: string;
      /** Omitted for public visitors. Pass to `applyOperationById`. */
      parameters?: Record<string, unknown>;
    }
  | { kind: "pipeline_run"; definitionId: string; nodeKey: string };

export interface ComputedValue {
  propertyName: string;
  computedAt: string | null;
  producer: {
    kind: "operation_run" | "pipeline_run";
    runId: string;
    nodeKey: string | null;
    sourceKind: string;
    sourceId: string;
  };
  /** False when the producing run recorded no inputs, so staleness is unknown. */
  inputsRecorded: boolean;
  inputCount: number;
  stale: boolean;
  changedInputs: ComputedValueChangedInput[];
  rerun: ComputedValueRerun | null;
}

export interface EntityComputedValues {
  entityId: string;
  values: ComputedValue[];
  staleCount: number;
}

export interface GetEntityComputedValuesOptions {
  /** Report one property only. */
  propertyName?: string;
}

type Dependencies = {
  transport: Types.OntologyTransport;
  scoped: (query?: Types.Query) => Types.Query;
  record: (value: unknown) => Record<string, unknown>;
  options: <T extends object>(
    value: T | undefined,
    method: string,
    allowed: readonly (keyof T & string)[],
  ) => T;
  uuid: (value: unknown, name: string) => string;
  text: (value: unknown, name: string) => string | undefined;
};

const optional = (value: unknown): string | null =>
  typeof value === "string" ? value : null;

export function createOntologyComputedValueReads({
  transport,
  scoped,
  record,
  options,
  uuid,
  text,
}: Dependencies) {
  const rows = (value: unknown): Record<string, unknown>[] =>
    Array.isArray(value) ? value.map((row) => record(row)) : [];

  const rerun = (value: unknown): ComputedValueRerun | null => {
    if (value == null) return null;
    const raw = record(value);
    if (raw.kind === "pipeline_run")
      return {
        kind: "pipeline_run",
        definitionId: String(raw.definition_id),
        nodeKey: String(raw.node_key),
      };
    return {
      kind: "operation_run",
      operationTypeId: String(raw.operation_type_id),
      operationTypeName: String(raw.operation_type_name),
      operationTypeLabel: String(raw.operation_type_label),
      targetEntityId: String(raw.target_entity_id),
      ...(raw.parameters != null
        ? { parameters: record(raw.parameters) }
        : {}),
    };
  };

  const value = (raw: Record<string, unknown>): ComputedValue => {
    const producer = record(raw.producer);
    return {
      propertyName: String(raw.property_name),
      computedAt: optional(raw.computed_at),
      producer: {
        kind: producer.kind as ComputedValue["producer"]["kind"],
        runId: String(producer.run_id),
        nodeKey: optional(producer.node_key),
        sourceKind: String(producer.source_kind),
        sourceId: String(producer.source_id),
      },
      inputsRecorded: raw.inputs_recorded === true,
      inputCount: typeof raw.input_count === "number" ? raw.input_count : 0,
      stale: raw.stale === true,
      changedInputs: rows(raw.changed_inputs).map((input) => ({
        entityId: optional(input.entity_id),
        entityName: optional(input.entity_name),
        entityType: optional(input.entity_type),
        change: input.change as ComputedValueChangedInput["change"],
        properties: Array.isArray(input.properties)
          ? input.properties.map(String)
          : [],
        restrictedPropertyCount:
          typeof input.restricted_property_count === "number"
            ? input.restricted_property_count
            : 0,
        changedAt: optional(input.changed_at),
      })),
      rerun: rerun(raw.rerun),
    };
  };

  return {
    /**
     * The entity's computed property values: the run that produced each one,
     * whether an input it read has changed since (`stale`), which inputs
     * changed, and how to produce it again (`rerun`). Re-running clears it.
     */
    async getEntityComputedValues(
      entityId: string,
      opts: GetEntityComputedValuesOptions = {},
    ): Promise<EntityComputedValues> {
      const o = options(opts, "getEntityComputedValues", ["propertyName"]);
      const propertyName = text(o.propertyName, "propertyName");
      const result = record(
        await transport.get(
          `/ontology/entities/${uuid(entityId, "entityId")}/computed-values`,
          scoped(propertyName ? { property_name: propertyName } : {}),
        ),
      );
      return {
        entityId: String(result.entity_id),
        values: rows(result.values).map(value),
        staleCount:
          typeof result.stale_count === "number" ? result.stale_count : 0,
      };
    },
  };
}
