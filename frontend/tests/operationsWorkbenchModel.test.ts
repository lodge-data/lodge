import { describe, expect, it } from "vitest";

import {
  actionEffectText,
  actionTransitionText,
  buildOperationsWorkbench,
} from "../src/modules/operations/operationsWorkbenchModel";
import type { OperationalModel } from "../src/modules/operations/types";

describe("operations workbench model", () => {
  const model: OperationalModel = {
    objects: [
      {
        name: "opportunity",
        display_name: "Opportunity",
        stratum: "operational",
        enabled: true,
        states: [
          { name: "new", display_name: "New", color: "#64748b", terminal: false },
          { name: "approved", display_name: "Approved", color: "#16a34a", terminal: true },
        ],
      },
    ],
    world_types: [
      {
        name: "person",
        display_name: "Person",
        stratum: "world",
        states: [
          { name: "qualified", display_name: "Qualified", color: "#2563eb", terminal: false },
          { name: "approved", display_name: "Approved", color: "#16a34a", terminal: true },
        ],
      },
    ],
    actions: [
      {
        id: "approve-contact",
        name: "approve_contact",
        display_name: "Approve contact",
        description: null,
        target_entity_type: "opportunity",
        parameter_schema: {},
        allowed_source_states: ["new"],
        resulting_state: "approved",
        approval_policy: {},
        side_effect_kind: "none",
        execution_adapter: "noop",
        adapter_config: {},
        effect_schema: {},
        status: "active",
        requires_approval: true,
        effects: [
          {
            verb: "update_entity_state",
            ref: "target",
            target: { ref: "target", entity_type: "person", stratum: "world", is_operational: false },
            state: "approved",
            relationship_type: null,
            from_target: null,
            to_target: null,
          },
        ],
      },
      {
        id: "quote-opportunity",
        name: "quote_opportunity",
        display_name: "Quote opportunity",
        description: null,
        target_entity_type: "opportunity",
        parameter_schema: {},
        allowed_source_states: ["new"],
        resulting_state: "approved",
        approval_policy: {},
        side_effect_kind: "none",
        execution_adapter: "noop",
        adapter_config: {},
        effect_schema: {},
        status: "active",
        requires_approval: false,
        effects: [
          {
            verb: "update_entity_state",
            ref: "target",
            target: { ref: "target", entity_type: "opportunity", stratum: "operational", is_operational: true },
            state: "approved",
            relationship_type: null,
            from_target: null,
            to_target: null,
          },
        ],
      },
    ],
    edges: [],
  };

  it("accepts actions that affect referenced world types", () => {
    const workbench = buildOperationsWorkbench(model, []);

    expect(workbench.issues).toEqual([]);
    expect(actionTransitionText(model.actions[0], workbench.targets.get("opportunity") ?? null)).toBe(
      "Moves New to Approved",
    );
    expect(actionEffectText(model.actions[0], workbench.targets)).toBe("Person");
  });

  it("accepts actions that run on a world type", () => {
    const workbench = buildOperationsWorkbench(
      {
        ...model,
        actions: [
          {
            ...model.actions[0],
            target_entity_type: "person",
            allowed_source_states: ["qualified"],
          },
        ],
      },
      [],
    );

    // A world type has no states, so the action's source states are not checked either.
    expect(workbench.issues).toEqual([]);
  });

  it("renders product labels instead of stable identifiers", () => {
    const workbench = buildOperationsWorkbench(model, []);

    expect(actionTransitionText(model.actions[1], workbench.targets.get("opportunity") ?? null)).toBe(
      "Moves New to Approved",
    );
    expect(actionTransitionText(model.actions[1], workbench.targets.get("opportunity") ?? null)).not.toContain("->");
    expect(actionEffectText(model.actions[1], workbench.targets)).toBe("Opportunity");
  });
});
