import { describe, expect, it } from "vitest";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import type { ActionNode } from "@/modules/operations/types";
import type {
  OperationalRule,
  OperationalRuleWrite,
} from "@/modules/operations/operationalRulesApi";
import {
  initialDraft,
  reviewArmedStateMessage,
  reviewInputRowValue,
  triggerClause,
  triggerStepHeading,
  triggerStepSaveCaption,
  triggerKindFor,
  triggersFor,
  triggerStepSentence,
  watchableActions,
} from "./RuleSetupDialogModel";

const action = {
  id: "op1",
  name: "escalate",
  display_name: "Escalate overdue case",
} as unknown as ActionNode;

function rule(overrides: Partial<OperationalRule>): OperationalRule {
  return {
    id: "r1",
    name: "advance",
    description: null,
    entity_type: "case",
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

describe("triggerStepHeading", () => {
  it("names the triggering action on the trigger step, not only on review", () => {
    expect(triggerStepHeading(action)).toBe(
      "When should this run Escalate overdue case?",
    );
  });

  it("degrades to a generic heading when no action is chosen yet", () => {
    expect(triggerStepHeading(null)).toBe("When should it wake?");
  });
});

describe("reviewArmedStateMessage", () => {
  it("says a brand-new automation will be saved off", () => {
    expect(reviewArmedStateMessage(null)).toBe(
      "It will be saved off. Turn it on from the Automations workbench after inspection.",
    );
  });

  it("says an armed automation stays armed, never that it will be saved off", () => {
    const message = reviewArmedStateMessage(rule({ enabled: true }));
    expect(message).toContain("armed");
    expect(message).toContain("live automation immediately");
    expect(message).not.toContain("saved off");
  });

  it("says an off automation stays off", () => {
    const message = reviewArmedStateMessage(rule({ enabled: false }));
    expect(message).toContain("off");
  });
});

describe("reviewInputRowValue", () => {
  it("shows the real binding when one is supplied", () => {
    expect(
      reviewInputRowValue({ required: false }, { property: "status" }),
    ).toBe("Object property: status");
  });

  it("omits the row for an unbound OPTIONAL input, instead of a confusing 'Not supplied'", () => {
    expect(reviewInputRowValue({ required: false }, undefined)).toBeNull();
  });

  it("flags an unbound REQUIRED input instead of silently omitting it", () => {
    expect(reviewInputRowValue({ required: true }, undefined)).toBe(
      "Required — no source chosen yet",
    );
  });
});

const proposeAssumption = {
  id: "op-propose",
  name: "propose_assumption",
  display_name: "Propose assumption",
  target_entity_type: "decision_episode",
} as unknown as ActionNode;
const runEvaluation = {
  id: "op-run",
  name: "run_evaluation",
  display_name: "Run evaluation",
  target_entity_type: "decision_episode",
} as unknown as ActionNode;
const otherTypeAction = {
  id: "op-other",
  name: "close_case",
  display_name: "Close case",
  target_entity_type: "case",
} as unknown as ActionNode;
const actions = [proposeAssumption, runEvaluation, otherTypeAction];
const entityTypes = [
  {
    name: "decision_episode",
    display_name: "Decision episode",
    properties: [
      { name: "tripped_by_event", type: "string" },
      { name: "risk_score", type: "number", display_name: "Risk score" },
    ],
  } as unknown as EntityType,
];

function draft(overrides: Partial<OperationalRuleWrite>): OperationalRuleWrite {
  return {
    ...initialDraft(null, runEvaluation),
    name: "Evaluate after proposal",
    ...overrides,
  };
}

describe("triggerStepSentence", () => {
  it("names both the triggering action and the action the automation runs", () => {
    expect(
      triggerStepSentence(
        draft({
          trigger_kind: "operation_outcome",
          trigger_config: {
            operation_type_id: "op-propose",
            outcome: "succeeded",
          },
        }),
        actions,
        entityTypes,
      ),
    ).toBe("When Propose assumption succeeds, run Run evaluation.");
  });

  it("uses the outcome's verb, and 'finishes' when any outcome wakes it", () => {
    const base = { operation_type_id: "op-propose" };
    const sentence = (outcome?: string) =>
      triggerStepSentence(
        draft({
          trigger_kind: "operation_outcome",
          trigger_config: outcome ? { ...base, outcome } : base,
        }),
        actions,
        entityTypes,
      );
    expect(sentence("failed")).toBe(
      "When Propose assumption fails, run Run evaluation.",
    );
    expect(sentence("cancelled")).toBe(
      "When Propose assumption is cancelled, run Run evaluation.",
    );
    expect(sentence()).toBe(
      "When Propose assumption finishes, run Run evaluation.",
    );
  });

  it("says 'any action' when no triggering action is chosen, matching the dispatcher", () => {
    expect(
      triggerStepSentence(
        draft({ trigger_kind: "operation_outcome", trigger_config: {} }),
        actions,
        entityTypes,
      ),
    ).toBe("When any action finishes, run Run evaluation.");
  });

  it("names the other trigger kinds with display names, not raw keys", () => {
    expect(
      triggerStepSentence(
        draft({
          trigger_kind: "property_changed",
          trigger_config: { property: "tripped_by_event" },
        }),
        actions,
        entityTypes,
      ),
    ).toBe("When Tripped By Event changes, run Run evaluation.");
    expect(
      triggerStepSentence(
        draft({
          trigger_kind: "property_changed",
          trigger_config: { property: "risk_score" },
        }),
        actions,
        entityTypes,
      ),
    ).toBe("When Risk score changes, run Run evaluation.");
    expect(
      triggerStepSentence(
        draft({
          trigger_kind: "state_dwell",
          trigger_config: { state: "open", threshold_seconds: 259200 },
        }),
        actions,
        entityTypes,
      ),
    ).toBe("When an object has been in open for 3 days, run Run evaluation.");
    expect(
      triggerStepSentence(
        draft({
          trigger_kind: "schedule",
          trigger_config: { schedule: "0 9 * * 1-5" },
        }),
        actions,
        entityTypes,
      ),
    ).toBe("On the schedule 0 9 * * 1-5 (UTC), run Run evaluation.");
  });
});

describe("triggerClause", () => {
  it("is the review step's Trigger row, naming the watched action", () => {
    expect(
      triggerClause(
        draft({
          trigger_kind: "operation_outcome",
          trigger_config: {
            operation_type_id: "op-propose",
            outcome: "succeeded",
          },
        }),
        actions,
        entityTypes,
      ),
    ).toBe("When Propose assumption succeeds");
  });
});

describe("triggerStepSaveCaption", () => {
  it("says saving does not turn it on when creating", () => {
    expect(triggerStepSaveCaption(null)).toBe(
      "Saving does not turn on the automation. You can review it in the workbench first.",
    );
  });

  it("says saving does not turn it on when editing a disarmed rule", () => {
    expect(triggerStepSaveCaption(rule({ enabled: false }))).toContain(
      "does not turn it on",
    );
  });

  it("states the real effect when editing an armed rule", () => {
    const caption = triggerStepSaveCaption(rule({ enabled: true }));
    expect(caption).toBe(
      "This automation is armed. Saving applies these changes to the live automation immediately.",
    );
    expect(caption).not.toContain("does not turn");
  });
});

describe("watchableActions", () => {
  it("offers only actions on the automation's object type", () => {
    expect(
      watchableActions(actions, "decision_episode", null).map(
        (item) => item.id,
      ),
    ).toEqual(["op-propose", "op-run"]);
  });

  it("keeps an already-saved watched action listed so editing never hides it", () => {
    expect(
      watchableActions(actions, "decision_episode", "op-other").map(
        (item) => item.id,
      ),
    ).toEqual(["op-propose", "op-run", "op-other"]);
  });
});

describe("triggers for a target type", () => {
  const vendor = { name: "vendor", stratum: "world" } as unknown as EntityType;
  const order = { name: "order", stratum: "operational" } as unknown as EntityType;

  it("offers no state trigger for a world record", () => {
    expect(triggersFor(vendor).map(([kind]) => kind)).toEqual([
      "property_changed",
      "operation_outcome",
      "schedule",
    ]);
    expect(triggersFor(order).map(([kind]) => kind)).toContain("state_entered");
  });

  it("starts a world record's rule on a property change", () => {
    expect(initialDraft(null, action, vendor).trigger_kind).toBe("property_changed");
    expect(initialDraft(null, action, order).trigger_kind).toBe("state_entered");
  });

  it("drops a state trigger when the rule moves to a world record", () => {
    expect(triggerKindFor("state_dwell", vendor)).toBe("property_changed");
    expect(triggerKindFor("schedule", vendor)).toBe("schedule");
    expect(triggerKindFor("state_dwell", order)).toBe("state_dwell");
  });
});
