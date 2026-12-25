import { describe, expect, it } from "vitest";

import type { EntityOperationType } from "@/modules/operations/entityAttentionApi";
import { operationForDriver } from "./entityOperationSelection";
import { proposalParameters, schemaFields } from "./entityActionParameters";

describe("entity action parameter form", () => {
  it("derives bounded fields from the operation JSON schema", () => {
    expect(
      schemaFields({
        type: "object",
        required: ["objective"],
        properties: {
          objective: { type: "string", title: "Objective" },
          duration: { type: "integer", default: 30 },
          confirmed: { type: "boolean" },
        },
      }),
    ).toEqual([
      {
        name: "objective",
        label: "Objective",
        type: "string",
        required: true,
        defaultValue: "",
      },
      {
        name: "duration",
        label: "Duration",
        type: "number",
        required: false,
        defaultValue: "30",
      },
      {
        name: "confirmed",
        label: "Confirmed",
        type: "boolean",
        required: false,
        defaultValue: "false",
      },
    ]);
  });

  it("preserves types and omits empty optional values", () => {
    const fields = schemaFields({
      required: ["objective"],
      properties: {
        objective: { type: "string" },
        duration: { type: "number" },
        note: { type: "string" },
        confirmed: { type: "boolean", default: false },
      },
    });
    expect(
      proposalParameters(fields, {
        objective: "Inspect the site",
        duration: "45",
        note: "",
        confirmed: "true",
      }),
    ).toEqual({
      objective: "Inspect the site",
      duration: 45,
      confirmed: true,
    });
  });
});

function operation(id: string, driver?: string): EntityOperationType {
  return {
    id,
    name: id,
    display_name: id,
    description: null,
    allowed_source_states: [],
    resulting_state: null,
    parameter_schema: {},
    adapter_config: driver ? { driver } : {},
    approval_policy: {},
  };
}

describe("operationForDriver", () => {
  it("selects the existing governed operation for a spatial candidate", () => {
    const operations = [
      operation("inspect"),
      operation("choose", "spatial_candidate_selection"),
    ];

    expect(
      operationForDriver(operations, "spatial_candidate_selection")?.id,
    ).toBe("choose");
    expect(operationForDriver(operations, "missing")).toBeUndefined();
  });
});
