import { describe, expect, it } from "vitest";

import type { ManagedPipelineTriggerRead } from "../managedPipelineTypes";
import {
  describeInterval,
  describeStartCondition,
  isConnectionOwned,
  startConditionState,
} from "./startConditionCopy";
import {
  draftError,
  draftFromTrigger,
  draftTriggerType,
  specsWithDraft,
} from "./startConditionDraft";
import { newStartCondition, triggerToSpec } from "./triggerSpecs";

function trigger(
  overrides: Partial<ManagedPipelineTriggerRead>,
): ManagedPipelineTriggerRead {
  return {
    id: "t1",
    definition_id: "d1",
    project_id: "p1",
    trigger_key: "daily_refresh",
    trigger_type: "cron",
    display_name: "daily_refresh",
    config: {
      schedule: "0 9 * * *",
      timezone: "America/Chicago",
      start_node_keys: ["a"],
      canvas_position: { x: 1, y: 2 },
    },
    enabled: true,
    last_fire_at: null,
    next_fire_at: "2026-10-27T14:00:00Z",
    created_at: "2026-10-01T00:00:00Z",
    updated_at: "2026-10-01T00:00:00Z",
    ...overrides,
  };
}

describe("describeStartCondition", () => {
  it("names each kind of start in plain words", () => {
    expect(describeStartCondition(trigger({}), null)).toBe(
      "Every day at 9:00 AM · Central (Chicago)",
    );
    expect(
      describeStartCondition(
        trigger({ config: { schedule: "0 9 * * *", timezone: "Europe/Berlin" } }),
        null,
      ),
    ).toBe("Every day at 9:00 AM · Europe/Berlin");
    expect(
      describeStartCondition(trigger({ config: { schedule: "0 9 * * *" } }), null),
    ).toBe("Every day at 9:00 AM");
    expect(
      describeStartCondition(trigger({ trigger_type: "manual", config: {} }), null),
    ).toBe("When someone clicks Run");
    expect(
      describeStartCondition(
        trigger({
          trigger_type: "connector_completion",
          config: { connector_id: "c1" },
        }),
        "Court Metrics",
      ),
    ).toBe("When Court Metrics gets new data");
    expect(
      describeStartCondition(
        trigger({
          trigger_type: "connector_event",
          config: { connector_id: "c1" },
        }),
        "Plant webhooks",
      ),
    ).toBe("When Plant webhooks sends new events");
  });

  it("describes a schedule by its timing alone", () => {
    expect(
      describeStartCondition(
        trigger({
          trigger_type: "interval",
          config: { interval_minutes: 360, start_node_keys: ["games"] },
        }),
        "Court Metrics",
      ),
    ).toBe("Every 6 hours");
  });

  it("formats intervals by their largest whole unit", () => {
    expect(describeInterval(60)).toBe("Every hour");
    expect(describeInterval(90)).toBe("Every 90 minutes");
    expect(describeInterval(2880)).toBe("Every 2 days");
  });
});

describe("startConditionState", () => {
  it("reports a switched-on condition as paused while the pipeline is paused", () => {
    expect(startConditionState(trigger({}), false)).toBe("paused");
    expect(startConditionState(trigger({}), true)).toBe("on");
    expect(startConditionState(trigger({ enabled: false }), false)).toBe("off");
  });

  it("never pauses a manual start", () => {
    expect(
      startConditionState(trigger({ trigger_type: "manual" }), false),
    ).toBe("on");
  });
});

describe("start condition drafts", () => {
  it("lets a schedule change like any schedule", () => {
    const pull = trigger({
      trigger_type: "interval",
      config: { interval_minutes: 60, start_node_keys: ["games"] },
    });
    expect(isConnectionOwned(pull)).toBe(false);
    const draft = draftFromTrigger(pull);
    expect(draftTriggerType(pull, { ...draft, choice: "manual" })).toBe(
      "manual",
    );
  });

  it("keeps the kind of a start that follows a connection", () => {
    const events = trigger({
      trigger_type: "connector_event",
      config: { connector_id: "c1" },
    });
    expect(isConnectionOwned(events)).toBe(true);
    const draft = draftFromTrigger(events);
    expect(draftTriggerType(events, { ...draft, choice: "manual" })).toBe(
      "connector_event",
    );
  });

  it("switches a schedule from calendar to interval and back", () => {
    const daily = trigger({});
    const draft = draftFromTrigger(daily);
    expect(draft.schedule.repeat).toBe("daily");
    const interval = {
      ...draft,
      schedule: {
        ...draft.schedule,
        repeat: "interval" as const,
        intervalAmount: "2",
        intervalUnit: "hours" as const,
      },
    };
    const [spec] = specsWithDraft([daily], daily, interval, "fallback");
    expect(spec.trigger_type).toBe("interval");
    expect(spec.config).toMatchObject({
      interval_minutes: 120,
      start_node_keys: ["a"],
      canvas_position: { x: 1, y: 2 },
    });
    expect(spec.config).not.toHaveProperty("schedule");
  });

  it("clears the next fire time when the schedule changes", () => {
    const daily = trigger({});
    const draft = draftFromTrigger(daily);
    const unchanged = specsWithDraft([daily], daily, draft, "x")[0];
    expect(unchanged.next_fire_at).toBe("2026-10-27T14:00:00Z");
    const moved = specsWithDraft([daily], daily, {
      ...draft,
      schedule: {
        ...draft.schedule,
        schedule: { ...draft.schedule.schedule, hour: 10 },
      },
    }, "x")[0];
    expect(moved.config?.schedule).toBe("0 10 * * *");
    expect(moved.next_fire_at).toBeNull();
  });

  it("rejects intervals outside 5 minutes to 30 days", () => {
    const daily = trigger({});
    const draft = draftFromTrigger(daily);
    const tooShort = {
      ...draft,
      schedule: {
        ...draft.schedule,
        repeat: "interval" as const,
        intervalAmount: "2",
        intervalUnit: "minutes" as const,
      },
    };
    expect(draftError(daily, tooShort)).not.toBeNull();
    expect(draftError(daily, draft)).toBeNull();
  });

  it("falls back to the description when the name is cleared", () => {
    const daily = trigger({});
    const draft = { ...draftFromTrigger(daily), name: "  " };
    expect(specsWithDraft([daily], daily, draft, "Every day")[0].display_name).toBe(
      "Every day",
    );
  });

  it("keeps the saved steps until the operator picks others", () => {
    const daily = trigger({
      config: {
        schedule: "0 9 * * *",
        timezone: "America/Chicago",
        target_node_keys: ["a"],
      },
    });
    const draft = draftFromTrigger(daily);
    expect(draft.startNodeKeys).toBeNull();
    expect(specsWithDraft([daily], daily, draft, "x")[0].config).toEqual(
      daily.config,
    );
    const [picked] = specsWithDraft(
      [daily],
      daily,
      { ...draft, startNodeKeys: ["b", "c", "b"] },
      "x",
    );
    expect(picked.config).toEqual({
      schedule: "0 9 * * *",
      timezone: "America/Chicago",
      start_node_keys: ["b", "c"],
    });
  });

  it("refuses a condition with no steps, which would start the whole pipeline", () => {
    const daily = trigger({});
    const draft = { ...draftFromTrigger(daily), startNodeKeys: [] };
    expect(draftError(daily, draft)).toMatch("at least one step");
  });

  it("adds a weekly schedule beside a daily one, each starting its own steps", () => {
    const daily = trigger({});
    const definition = { id: "d1", project_id: "p1", triggers: [daily] };
    const weekly = newStartCondition(definition, null);
    const draft = draftFromTrigger(weekly);
    expect(draft.startNodeKeys).toEqual([]);
    expect(draftError(weekly, draft)).toMatch("at least one step");

    const chosen = {
      ...draft,
      schedule: {
        ...draft.schedule,
        repeat: "weekly" as const,
        schedule: { ...draft.schedule.schedule, weekday: 1 },
      },
      startNodeKeys: ["b"],
    };
    expect(draftError(weekly, chosen)).toBeNull();
    const specs = specsWithDraft([daily], weekly, chosen, "Every Monday");
    expect(specs).toHaveLength(2);
    expect(specs[0]).toEqual(triggerToSpec(daily));
    expect(specs[1]).toMatchObject({
      trigger_key: weekly.trigger_key,
      trigger_type: "cron",
      display_name: "Every Monday",
      enabled: true,
      next_fire_at: null,
      config: { start_node_keys: ["b"] },
    });
    expect(specs[1].config?.schedule).toMatch(/ 1$/);
  });
});
