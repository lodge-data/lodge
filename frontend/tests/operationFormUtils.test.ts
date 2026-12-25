import { describe, expect, it } from "vitest";
import {
  operationFormFromSummary,
  operationPayloadFromForm,
} from "../src/modules/admin/entityTypes/operationFormUtils";
import type { OperationFormState, OperationTypeSummary } from "../src/modules/admin/entityTypes/types";

describe("operation form utilities", () => {
  it("serializes operator inputs into the operation parameter schema", () => {
    const form = baseOperationForm({
      inputs: [
        {
          id: "input-1",
          name: "reason",
          label: "Reason",
          type: "string",
          required: true,
          description: "Why this order is being cancelled.",
        },
      ],
    });

    const payload = operationPayloadFromForm(form, "order", "project-1");

    expect(payload.parameter_schema).toMatchObject({
      type: "object",
      properties: {
        reason: {
          type: "string",
          title: "Reason",
          description: "Why this order is being cancelled.",
        },
      },
      required: ["reason"],
    });
  });

  it("preserves advanced input schema metadata when saving guided inputs", () => {
    const form = baseOperationForm({
      parameterSchema: {
        type: "object",
        properties: {
          reason: {
            type: "string",
            title: "Reason",
            enum: ["duplicate", "customer_request"],
          },
        },
      },
      inputs: [
        {
          id: "input-1",
          name: "reason",
          label: "Cancel reason",
          type: "string",
          required: true,
          description: "",
        },
      ],
    });

    const payload = operationPayloadFromForm(form, "order", "project-1");

    expect(payload.parameter_schema).toMatchObject({
      properties: {
        reason: {
          type: "string",
          title: "Cancel reason",
          enum: ["duplicate", "customer_request"],
        },
      },
      required: ["reason"],
    });
  });

  it("maps friendly field assignments to operation-run parameters", () => {
    const form = baseOperationForm({
      inputs: [
        {
          id: "input-1",
          name: "reason",
          label: "Reason",
          type: "string",
          required: true,
          description: "",
        },
      ],
      effects: [
        {
          id: "effect-1",
          kind: "update_target_properties",
          ref: "",
          entityType: "",
          canonicalName: "",
          entityRef: "target",
          state: "",
          relationshipType: "",
          relationshipRef: "",
          fromRef: "target",
          toRef: "target",
          propertyAssignments: [
            {
              id: "assignment-1",
              property: "revision_notes",
              sourceKind: "input",
              source: "reason",
            },
          ],
          propertiesText: "",
        },
      ],
    });

    const payload = operationPayloadFromForm(form, "order", "project-1");

    expect(payload.effect_schema).toEqual({
      version: 1,
      effects: [
        {
          kind: "update_target_properties",
          properties: {
            revision_notes: { parameter: "reason" },
          },
        },
      ],
    });
  });

  it("loads existing parameter and effect schemas into friendly form rows", () => {
    const form = operationFormFromSummary({
      id: "operation-1",
      name: "cancel_order",
      display_name: "Cancel order",
      status: "active",
      allowed_source_states: ["new"],
      resulting_state: "cancelled",
      execution_adapter: "noop",
      parameter_schema: {
        type: "object",
        properties: {
          reason: {
            type: "string",
            title: "Reason",
            description: "Why this order is being cancelled.",
          },
        },
        required: ["reason"],
      },
      effect_schema: {
        version: 1,
        effects: [
          {
            kind: "update_target_properties",
            properties: {
              revision_notes: { parameter: "reason" },
            },
          },
        ],
      },
    } satisfies OperationTypeSummary);

    expect(form.inputs).toMatchObject([
      {
        name: "reason",
        label: "Reason",
        type: "string",
        required: true,
        description: "Why this order is being cancelled.",
      },
    ]);
    expect(form.effects[0]?.propertyAssignments).toMatchObject([
      {
        property: "revision_notes",
        sourceKind: "input",
        source: "reason",
      },
    ]);
  });
});

function baseOperationForm(
  patch: Partial<OperationFormState> = {},
): OperationFormState {
  return {
    name: "cancel_order",
    display_name: "Cancel order",
    parameterSchema: { type: "object" },
    inputs: [],
    allowedStates: ["new"],
    resultingState: "cancelled",
    executionAdapter: "noop",
    adapterConfig: {},
    approvalPolicy: {},
    requiresApproval: true,
    allowAutoExecute: false,
    effects: [],
    ...patch,
  };
}
