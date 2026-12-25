/**
 * "What would resolve this" is a filter, and the filter is the feature.
 *
 * An entity's operation list is every action defined for its type. Handed to
 * an operator whole it is a manual; filtered to the ones the runtime would
 * accept for the state the object is in RIGHT NOW, it is a next step. The
 * difference between those two is the whole value of the panel, and neither
 * one throws.
 */

import { describe, expect, it } from "vitest";

import {
  needsParameters,
  operationsAdmittingState,
  type EntityOperationType,
} from "./entityAttentionApi";

function operation(
  name: string,
  allowed_source_states: string[],
  parameter_schema: Record<string, unknown> = {},
): EntityOperationType {
  return {
    id: `op-${name}`,
    name,
    display_name: name,
    description: null,
    allowed_source_states,
    resulting_state: null,
    parameter_schema,
    adapter_config: {},
    approval_policy: {},
  };
}

describe("operationsAdmittingState", () => {
  it("keeps only the operations the runtime would accept now", () => {
    const admitted = operationsAdmittingState(
      [
        operation("restart", ["stuck"]),
        operation("decommission", ["retired"]),
        operation("inspect", ["running", "stuck"]),
      ],
      "stuck",
    );
    expect(admitted.map((row) => row.name)).toEqual(["restart", "inspect"]);
  });

  it("treats an empty allowed_source_states as unrestricted", () => {
    // The runtime's own reading of the column. Reading empty as "matches
    // nothing" would hide every action a type never bothered to constrain,
    // which is most of them.
    const admitted = operationsAdmittingState(
      [operation("annotate", []), operation("decommission", ["retired"])],
      "stuck",
    );
    expect(admitted.map((row) => row.name)).toEqual(["annotate"]);
  });

  it("offers nothing when the object has no state", () => {
    // Guessing here would offer an action the runtime may refuse, on the one
    // panel whose job is to say what will work.
    expect(operationsAdmittingState([operation("restart", [])], null)).toEqual([]);
    expect(operationsAdmittingState([operation("restart", [])], "")).toEqual([]);
  });
});

describe("needsParameters", () => {
  it("is true only when the schema demands a value nobody has", () => {
    expect(needsParameters(operation("restart", [], {}))).toBe(false);
    expect(
      needsParameters(
        operation("restart", [], { type: "object", properties: { note: {} } }),
      ),
    ).toBe(false);
    expect(
      needsParameters(operation("email", [], { type: "object", required: [] })),
    ).toBe(false);
    expect(
      needsParameters(
        operation("email", [], { type: "object", required: ["subject"] }),
      ),
    ).toBe(true);
  });
});
