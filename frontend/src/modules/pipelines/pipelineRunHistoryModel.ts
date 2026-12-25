/**
 * Pure helpers behind the pipeline History list and run detail page:
 * filtering, collapsing repeated failures, the step timeline geometry and
 * the comparison against the run before.
 */

import type { ManagedPipelineRunNodeRead, ManagedPipelineRunRead } from "./api";
import { numberCount } from "./pipelineRunUi";

export type RunStatusFilter =
  | "all"
  | "succeeded"
  | "failed"
  | "running"
  | "cancelled";

const FAILED_STATUSES = new Set(["failed", "blocked"]);
const RUNNING_STATUSES = new Set(["pending", "running", "awaiting_approval"]);
const CANCELLED_STATUSES = new Set(["cancelled", "skipped"]);

export function runMatchesStatusFilter(
  run: ManagedPipelineRunRead,
  filter: RunStatusFilter,
): boolean {
  switch (filter) {
    case "all":
      return true;
    case "succeeded":
      return run.status === "succeeded";
    case "failed":
      return FAILED_STATUSES.has(run.status);
    case "running":
      return RUNNING_STATUSES.has(run.status);
    case "cancelled":
      return CANCELLED_STATUSES.has(run.status);
  }
}

/** The test case a run executed, when it was started from the Tests tab. */
export function runTestScenarioName(run: ManagedPipelineRunRead): string | null {
  const scenario = run.input_fingerprints?.test_scenario;
  if (!scenario || typeof scenario !== "object") return null;
  const name = (scenario as Record<string, unknown>).name;
  return typeof name === "string" && name.trim() ? name.trim() : null;
}

/** One History row: a run plus the identical failures right behind it. */
export interface RunHistoryGroup {
  run: ManagedPipelineRunRead;
  repeats: ManagedPipelineRunRead[];
}

/**
 * Collapse back-to-back failures that share a trigger and an error into one
 * row. A burst of identical failures reads as one problem; every collapsed
 * run stays reachable through the row's expander.
 */
export function groupRepeatedFailures(
  runs: ManagedPipelineRunRead[],
): RunHistoryGroup[] {
  const groups: RunHistoryGroup[] = [];
  for (const run of runs) {
    const last = groups[groups.length - 1];
    if (last && isRepeatOf(run, last.run)) {
      last.repeats.push(run);
    } else {
      groups.push({ run, repeats: [] });
    }
  }
  return groups;
}

function isRepeatOf(
  run: ManagedPipelineRunRead,
  head: ManagedPipelineRunRead,
): boolean {
  return (
    FAILED_STATUSES.has(run.status) &&
    run.status === head.status &&
    run.trigger_reason === head.trigger_reason &&
    (run.terminal_error_summary ?? "") === (head.terminal_error_summary ?? "") &&
    failedStepKeys(run).join("\u0000") === failedStepKeys(head).join("\u0000")
  );
}

function failedStepKeys(run: ManagedPipelineRunRead): string[] {
  return (run.nodes ?? [])
    .filter((node) => FAILED_STATUSES.has(node.status))
    .map((node) => node.node_key)
    .sort();
}

/** The first step that failed, in execution order, for "re-run from here". */
export function firstFailedStep(
  run: ManagedPipelineRunRead,
): ManagedPipelineRunNodeRead | null {
  const failed = (run.nodes ?? []).filter((node) =>
    FAILED_STATUSES.has(node.status),
  );
  if (failed.length === 0) return null;
  return [...failed].sort(
    (a, b) => timestamp(a.started_at ?? a.created_at) - timestamp(b.started_at ?? b.created_at),
  )[0];
}

/** Steps in the order they ran; steps that never started go last. */
export function stepsInRunOrder(
  run: ManagedPipelineRunRead,
): ManagedPipelineRunNodeRead[] {
  return [...(run.nodes ?? [])].sort((a, b) => {
    const aStart = a.started_at ? timestamp(a.started_at) : Number.POSITIVE_INFINITY;
    const bStart = b.started_at ? timestamp(b.started_at) : Number.POSITIVE_INFINITY;
    if (aStart !== bStart) return aStart - bStart;
    return a.node_key.localeCompare(b.node_key);
  });
}

/** Where a step's bar sits on the run timeline, as fractions of the run. */
export interface TimelineBar {
  offset: number;
  width: number;
}

export function stepTimelineBar(
  run: ManagedPipelineRunRead,
  node: ManagedPipelineRunNodeRead,
  now: number,
): TimelineBar | null {
  if (!run.started_at || !node.started_at) return null;
  const runStart = timestamp(run.started_at);
  const runEnd = run.completed_at ? timestamp(run.completed_at) : now;
  const span = runEnd - runStart;
  if (!Number.isFinite(span) || span <= 0) return { offset: 0, width: 1 };
  const nodeStart = timestamp(node.started_at);
  const nodeEnd = node.completed_at ? timestamp(node.completed_at) : now;
  const offset = clamp01((nodeStart - runStart) / span);
  const width = clamp01((nodeEnd - nodeStart) / span);
  return { offset, width: Math.min(width, 1 - offset) };
}

type StepVolumeUnit = "rows" | "files" | "records";

export interface StepVolume {
  value: number;
  unit: StepVolumeUnit;
}

/** The main "how much did this step handle" figure for a step. */
export function stepVolume(node: ManagedPipelineRunNodeRead): StepVolume | null {
  const counts = node.counts ?? {};
  const rows =
    numberCount(counts, "row_count") ?? numberCount(counts, "rows_processed");
  if (rows !== null) return { value: rows, unit: "rows" };
  const files = numberCount(counts, "processed_files");
  if (files !== null) return { value: files, unit: "files" };
  const records = numberCount(counts, "entity_count");
  if (records !== null) return { value: records, unit: "records" };
  return null;
}

/**
 * The newest successful run older than ``run`` in the same list: the
 * known-good baseline its step volumes are compared with.
 */
export function previousSuccessfulRun(
  runs: ManagedPipelineRunRead[],
  run: ManagedPipelineRunRead,
): ManagedPipelineRunRead | null {
  const index = runs.findIndex((candidate) => candidate.id === run.id);
  if (index < 0) return null;
  return (
    runs
      .slice(index + 1)
      .find((candidate) => candidate.status === "succeeded" && !candidate.content_withheld) ??
    null
  );
}

export type StepComparison =
  /** The baseline run did not have this step. */
  | { kind: "new" }
  /** Difference from the baseline, when both runs report the same unit. */
  | { kind: "changed"; delta: number | null };

export function compareStepWithPrevious(
  node: ManagedPipelineRunNodeRead,
  previousRun: ManagedPipelineRunRead | null,
): StepComparison | null {
  if (!previousRun) return null;
  const previousNode = (previousRun.nodes ?? []).find(
    (candidate) => candidate.node_key === node.node_key,
  );
  if (!previousNode) return { kind: "new" };
  const current = stepVolume(node);
  const previous = stepVolume(previousNode);
  const delta =
    current && previous && current.unit === previous.unit
      ? current.value - previous.value
      : null;
  return { kind: "changed", delta };
}

function timestamp(value: string): number {
  return Date.parse(value);
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}
