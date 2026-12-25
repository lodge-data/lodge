import { describe, expect, it } from "vitest";

import {
  buildRuleTrends,
  extractFailureSamples,
} from "../src/modules/quality/display";
import type {
  AssetQualityResponse,
  QualityRun,
} from "../src/modules/quality/api";

function run(overrides: Partial<QualityRun>): QualityRun {
  return {
    id: overrides.id ?? crypto.randomUUID(),
    rule_id: overrides.rule_id ?? "rule-a",
    rule_name: overrides.rule_name ?? "Email pattern",
    rule_type: overrides.rule_type ?? "regex",
    outcome: overrides.outcome ?? "fail",
    metric: overrides.metric ?? null,
    message: overrides.message ?? null,
    ran_at: overrides.ran_at ?? "2026-04-30T09:00:00.000Z",
  };
}

describe("asset quality display helpers", () => {
  it("extracts evaluator failure samples without exposing pass metrics", () => {
    expect(
      extractFailureSamples(
        run({
          outcome: "pass",
          metric: { violation_sample: ["ignored"] },
        }),
      ),
    ).toEqual([]);

    expect(
      extractFailureSamples(
        run({
          metric: {
            violation_sample: ["bad-email"],
            duplicate_value_sample: ["A-1"],
            missing_value_sample: [],
          },
        }),
      ),
    ).toEqual([
      { label: "violation sample", values: ["bad-email"] },
      { label: "duplicate value sample", values: ["A-1"] },
    ]);
  });

  it("stringifies sampled violation rows and caps displayed samples", () => {
    const samples = extractFailureSamples(
      run({
        rule_type: "custom_sql",
        metric: {
          violation_sample: [
            { id: 1, email: null },
            { id: 2, email: "bad@example.com" },
            { id: 3 },
            { id: 4 },
            { id: 5 },
            { id: 6 },
          ],
        },
      }),
    );

    expect(samples).toHaveLength(1);
    expect(samples[0].values).toHaveLength(5);
    expect(samples[0].values[0]).toBe('{"id":1,"email":null}');
  });

  it("builds chronological per-rule trends from newest-first API runs", () => {
    const data: AssetQualityResponse = {
      rules: [
        {
          id: "rule-a",
          name: "Email pattern",
          rule_type: "regex",
          config: null,
          description: null,
          enabled: true,
        },
      ],
      runs: [
        run({ id: "new", ran_at: "2026-04-30T09:10:00.000Z" }),
        run({ id: "old", ran_at: "2026-04-30T09:00:00.000Z" }),
        run({
          id: "other-rule",
          rule_id: "rule-b",
          ran_at: "2026-04-30T09:05:00.000Z",
        }),
      ],
      latest_by_rule: {},
    };

    expect(buildRuleTrends(data)).toEqual([
      {
        ruleId: "rule-a",
        ruleName: "Email pattern",
        runs: [data.runs[1], data.runs[0]],
      },
    ]);
  });
});
