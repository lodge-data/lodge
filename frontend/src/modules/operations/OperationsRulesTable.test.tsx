import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import { OperationsRulesTable } from "./OperationsRulesTable";
import type { OperationalRule } from "./operationalRulesApi";

const rule: OperationalRule = {
  id: "r1",
  name: "Escalate on trip",
  description: null,
  entity_type: "decision_episode",
  trigger_kind: "property_changed",
  trigger_config: { property: "tripped_by_event" },
  condition: {},
  effect_kind: "propose_operation",
  operation_type_id: "op1",
  parameter_bindings: {},
  enabled: true,
  timezone_name: "UTC",
  next_fire_at: null,
  last_fired_bucket: null,
  project_branch_id: null,
};

const entityTypes = [
  {
    name: "decision_episode",
    display_name: "Decision episode",
    properties: [
      { name: "tripped_by_event", display_name: "Tripped by event" },
    ],
  } as unknown as EntityType,
];

function render(props: Partial<Parameters<typeof OperationsRulesTable>[0]> = {}) {
  return renderToStaticMarkup(
    <OperationsRulesTable
      rules={[rule]}
      loading={false}
      error={null}
      onRuleChanged={vi.fn()}
      onNewRule={vi.fn()}
      onEditRule={vi.fn()}
      {...props}
    />,
  );
}

describe("OperationsRulesTable rule rows", () => {
  it("shows the entity type's and property's display names instead of raw schema keys", () => {
    const markup = render({ entityTypes });
    expect(markup).toContain("Decision episode");
    expect(markup).toContain("Tripped by event");
    expect(markup).not.toContain("decision_episode");
    expect(markup).not.toContain("tripped_by_event");
  });

  it("humanizes the keys when the schema is not passed, never showing raw keys", () => {
    const markup = render();
    expect(markup).toContain("Decision Episode");
    expect(markup).toContain("Tripped By Event");
    expect(markup).not.toContain("decision_episode");
    expect(markup).not.toContain("tripped_by_event");
  });

  it("humanizes a property that the schema declares without a display name", () => {
    const markup = render({
      entityTypes: [
        {
          name: "decision_episode",
          display_name: "Decision episode",
          properties: [{ name: "tripped_by_event", type: "string" }],
        } as unknown as EntityType,
      ],
    });
    expect(markup).toContain("Decision episode");
    expect(markup).toContain("Tripped By Event");
    expect(markup).not.toContain("tripped_by_event");
  });

  it("names the watched action in an operation-outcome trigger", () => {
    const markup = render({
      rules: [
        {
          ...rule,
          trigger_kind: "operation_outcome",
          trigger_config: { operation_type_id: "op0", outcome: "succeeded" },
        },
      ],
      actionNames: { op0: "Propose assumption" },
      entityTypes,
    });
    expect(markup).toContain("When Propose assumption succeeded");
  });
});
