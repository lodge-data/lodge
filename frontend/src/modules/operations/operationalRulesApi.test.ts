import { describe, expect, it } from "vitest";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import {
  entityTypeDisplayName,
  triggerSummary,
  type OperationalRule,
} from "./operationalRulesApi";

function rule(overrides: Partial<OperationalRule>): OperationalRule {
  return {
    id: "r1",
    name: "advance",
    description: null,
    entity_type: "church",
    trigger_kind: "state_entered",
    trigger_config: {},
    condition: {},
    effect_kind: "propose_operation",
    operation_type_id: "op1",
    parameter_bindings: {},
    enabled: false,
    timezone_name: "UTC",
    next_fire_at: null,
    last_fired_bucket: null,
    project_branch_id: null,
    ...overrides,
  };
}

describe("triggerSummary", () => {
  it("says when a rule wakes, in words an operator uses", () => {
    expect(
      triggerSummary(rule({ trigger_kind: "state_entered", trigger_config: { state: "drafting" } })),
    ).toBe("When an object enters drafting");
  });

  it("renders a dwell threshold as a duration, not seconds", () => {
    // 259200 tells an operator nothing; "3 days" is the thing they configured.
    expect(
      triggerSummary(
        rule({
          trigger_kind: "state_dwell",
          trigger_config: { state: "sent", threshold_seconds: 259200 },
        }),
      ),
    ).toBe("When an object has been in sent for 3 days");
    expect(
      triggerSummary(
        rule({
          trigger_kind: "state_dwell",
          trigger_config: { state: "sent", threshold_seconds: 7200 },
        }),
      ),
    ).toBe("When an object has been in sent for 2 hours");
    expect(
      triggerSummary(
        rule({
          trigger_kind: "state_dwell",
          trigger_config: { state: "sent", threshold_seconds: 90 },
        }),
      ),
    ).toBe("When an object has been in sent for 2 minutes");
  });

  it("names the schedule and its zone, since a cron alone is ambiguous", () => {
    expect(
      triggerSummary(
        rule({
          trigger_kind: "schedule",
          trigger_config: { schedule: "0 8 * * *" },
          timezone_name: "America/Chicago",
        }),
      ),
    ).toBe("On a schedule (0 8 * * *, America/Chicago)");
  });

  it("degrades to something readable when config is incomplete", () => {
    expect(triggerSummary(rule({ trigger_kind: "state_entered", trigger_config: {} }))).toBe(
      "When an object changes state",
    );
    expect(triggerSummary(rule({ trigger_kind: "operation_outcome", trigger_config: {} }))).toBe(
      "When an operation finishes",
    );
  });

  it("names the watched operation type when trigger_config.operation_type_id is set", () => {
    const actionNames = { "op-review": "Review case" };
    expect(
      triggerSummary(
        rule({
          trigger_kind: "operation_outcome",
          trigger_config: { operation_type_id: "op-review", outcome: "succeeded" },
        }),
        actionNames,
      ),
    ).toBe("When Review case succeeded");
    expect(
      triggerSummary(
        rule({
          trigger_kind: "operation_outcome",
          trigger_config: { operation_type_id: "op-review" },
        }),
        actionNames,
      ),
    ).toBe("When Review case finishes");
  });

  it("falls back to the outcome alone when the operation id has no known name", () => {
    expect(
      triggerSummary(
        rule({
          trigger_kind: "operation_outcome",
          trigger_config: { operation_type_id: "unknown-op", outcome: "failed" },
        }),
        {},
      ),
    ).toBe("When an operation failed");
  });

  it("shows a property's display name instead of its raw schema key, when the schema is known", () => {
    const entityTypes = [
      {
        name: "decision_episode",
        display_name: "Decision episode",
        properties: [
          { name: "tripped_by_event", display_name: "Tripped by event" },
        ],
      } as unknown as EntityType,
    ];
    expect(
      triggerSummary(
        rule({
          entity_type: "decision_episode",
          trigger_kind: "property_changed",
          trigger_config: { property: "tripped_by_event" },
        }),
        {},
        entityTypes,
      ),
    ).toBe("When Tripped by event changes");
  });

  it("humanizes the property key when the schema is not known", () => {
    expect(
      triggerSummary(
        rule({
          entity_type: "decision_episode",
          trigger_kind: "property_changed",
          trigger_config: { property: "tripped_by_event" },
        }),
      ),
    ).toBe("When Tripped By Event changes");
  });

  it("humanizes the property key when the declared property has no display name (the normal stored shape)", () => {
    const entityTypes = [
      {
        name: "decision_episode",
        display_name: "Decision episode",
        properties: [{ name: "tripped_by_event", type: "string" }],
      } as unknown as EntityType,
    ];
    expect(
      triggerSummary(
        rule({
          entity_type: "decision_episode",
          trigger_kind: "property_changed",
          trigger_config: { property: "tripped_by_event" },
        }),
        {},
        entityTypes,
      ),
    ).toBe("When Tripped By Event changes");
  });
});

describe("entityTypeDisplayName", () => {
  it("resolves a known entity type's display name", () => {
    const entityTypes = [
      { name: "decision_episode", display_name: "Decision episode" } as unknown as EntityType,
    ];
    expect(entityTypeDisplayName(entityTypes, "decision_episode")).toBe(
      "Decision episode",
    );
  });

  it("falls back to the humanized name for an unknown or undisplayed entity type", () => {
    expect(entityTypeDisplayName([], "decision_episode")).toBe(
      "Decision Episode",
    );
    const entityTypes = [
      { name: "decision_episode", display_name: "" } as unknown as EntityType,
    ];
    expect(entityTypeDisplayName(entityTypes, "decision_episode")).toBe(
      "Decision Episode",
    );
  });
});
