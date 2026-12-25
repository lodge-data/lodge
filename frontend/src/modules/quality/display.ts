import type { AssetQualityResponse, QualityRun } from "./api";

export interface FailureSample {
  label: string;
  values: string[];
}

export interface RuleTrend {
  ruleId: string;
  ruleName: string;
  runs: QualityRun[];
}

const SAMPLE_KEYS = [
  "violation_sample",
  "duplicate_value_sample",
  "missing_value_sample",
];
const MAX_SAMPLE_VALUES = 5;
const MAX_SAMPLE_LENGTH = 180;
const MAX_TREND_RUNS = 16;

function readableMetricLabel(key: string): string {
  return key.replace(/_/g, " ");
}

function sampleValueToText(value: unknown): string {
  const text =
    typeof value === "string" ? value : (JSON.stringify(value, null, 0) ?? "");
  return text.length > MAX_SAMPLE_LENGTH
    ? `${text.slice(0, MAX_SAMPLE_LENGTH)}...`
    : text;
}

export function extractFailureSamples(run: QualityRun): FailureSample[] {
  if (run.outcome === "pass" || !run.metric) return [];
  return SAMPLE_KEYS.flatMap((key) => {
    const raw = run.metric?.[key];
    if (!Array.isArray(raw) || raw.length === 0) return [];
    return [
      {
        label: readableMetricLabel(key),
        values: raw.slice(0, MAX_SAMPLE_VALUES).map(sampleValueToText),
      },
    ];
  });
}

export function buildRuleTrends(data: AssetQualityResponse): RuleTrend[] {
  return data.rules
    .map((rule) => {
      const runs = data.runs
        .filter((run) => run.rule_id === rule.id)
        .sort(
          (left, right) =>
            new Date(left.ran_at).getTime() - new Date(right.ran_at).getTime(),
        )
        .slice(-MAX_TREND_RUNS);
      return { ruleId: rule.id, ruleName: rule.name, runs };
    })
    .filter((trend) => trend.runs.length > 0);
}
