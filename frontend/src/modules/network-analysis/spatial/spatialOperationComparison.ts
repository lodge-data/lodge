import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import type { OperationRunSummary } from "@/modules/approvals/api";

import {
  parseSpatialOutcome,
  spatialOutcomeReplay,
  type SpatialOutcome,
} from "./spatialOutcome";

export const OPERATION_COMPARISON_SCHEMA =
  "lodge.external-task-outcome-comparison.v1";
export const OPERATION_COMPARISON_CONTROL_AUDIT_SCHEMA =
  "lodge.external-task-comparison-control-audit.v1";
export const MAX_OPERATION_COMPARISON_ALTERNATIVES = 4;
export const SPATIAL_ALTERNATIVE_COLORS = [
  "#22d3ee",
  "#f59e0b",
  "#a78bfa",
  "#34d399",
] as const;

export interface SpatialOperationMetric {
  name: string;
  display_name: string;
  unit: string;
  value: number;
  passed: boolean;
  minimum?: number;
  maximum?: number;
}

export interface SpatialOperationAlternative {
  operation_run_id: string;
  operation_name: string | null;
  operation_display_name: string | null;
  status: "succeeded" | "failed";
  task_type: string;
  task_id: string;
  metric_evaluation_status: "passed" | "failed" | null;
  metrics: SpatialOperationMetric[];
  spatial_outcome: SpatialOutcome;
  controller: { name: string; version: string | null } | null;
  policy: {
    name: string;
    version: string;
    checkpoint_sha256: string;
    configuration_sha256: string;
  } | null;
  inference_count: number | null;
  evidence_manifest_sha256: string | null;
}

export interface SpatialOperationComparison {
  schema: typeof OPERATION_COMPARISON_SCHEMA;
  world_snapshot: { id: string; sha256: string };
  site_model_id: string;
  target_entity_id: string;
  same_task_type: boolean;
  control_audit: {
    schema: typeof OPERATION_COMPARISON_CONTROL_AUDIT_SCHEMA;
    status: "identical" | "different" | "incomplete";
    controlled: boolean;
    missing_operation_run_ids: string[];
    different_dimensions: string[];
  };
  shared_metrics: Array<{
    name: string;
    display_name: string;
    unit: string;
  }>;
  alternatives: SpatialOperationAlternative[];
}

export async function fetchSpatialOperationComparison(
  runIds: readonly string[],
  signal?: AbortSignal,
): Promise<SpatialOperationComparison> {
  if (
    runIds.length < 2 ||
    runIds.length > MAX_OPERATION_COMPARISON_ALTERNATIVES ||
    new Set(runIds).size !== runIds.length
  ) {
    throw new Error(
      defineSourceText("Select between two and four unique simulated outcomes"),
    );
  }
  const params = new URLSearchParams();
  runIds.forEach((runId) => params.append("run_id", runId));
  const value = await apiFetch<unknown>(
    `/ontology/operation-runs/comparison?${params.toString()}`,
    { signal },
  );
  const comparison = parseSpatialOperationComparison(value);
  if (!comparison)
    throw new Error(
      defineSourceText("The operation comparison response was incomplete"),
    );
  return comparison;
}

export function comparableSpatialRuns(
  runs: readonly OperationRunSummary[],
): OperationRunSummary[] {
  const bySnapshot = new Map<string, OperationRunSummary[]>();
  runs.forEach((run) => {
    const replay = spatialOutcomeReplay(run);
    if (!replay) return;
    const group = bySnapshot.get(replay.snapshotId) ?? [];
    group.push(run);
    bySnapshot.set(replay.snapshotId, group);
  });
  const eligibleIds = new Set(
    [...bySnapshot.values()]
      .filter((group) => group.length >= 2)
      .flatMap((group) => group.map((run) => run.id)),
  );
  return runs.filter((run) => eligibleIds.has(run.id));
}

export function sameComparisonWorld(
  left: OperationRunSummary,
  right: OperationRunSummary,
): boolean {
  const leftReplay = spatialOutcomeReplay(left);
  const rightReplay = spatialOutcomeReplay(right);
  return Boolean(
    leftReplay &&
    rightReplay &&
    leftReplay.snapshotId === rightReplay.snapshotId,
  );
}

export function toggleSpatialComparisonRun(
  selectedIds: ReadonlySet<string>,
  run: OperationRunSummary,
  comparable: readonly OperationRunSummary[],
): Set<string> {
  const next = new Set(selectedIds);
  if (next.delete(run.id)) return next;
  const first = comparable.find((candidate) => next.has(candidate.id));
  if (first && !sameComparisonWorld(first, run)) next.clear();
  if (next.size < MAX_OPERATION_COMPARISON_ALTERNATIVES) next.add(run.id);
  return next;
}

export function operationAlternativeLabel(
  alternative: SpatialOperationAlternative,
): string {
  return (
    alternative.operation_display_name ??
    alternative.operation_name ??
    alternative.task_type
  );
}

export function spatialRunControllerLabel(
  run: OperationRunSummary,
): string | null {
  const resourceTask = record(run.result?.resource_task);
  const externalTask = record(resourceTask?.external_task);
  const result = record(externalTask?.result);
  const policy = record(result?.policy);
  if (text(policy?.name)) {
    return text(policy.version)
      ? `${policy.name} v${policy.version}`
      : policy.name;
  }
  if (!text(result?.controller)) return null;
  return text(result.controller_version)
    ? `${result.controller} · ${result.controller_version}`
    : result.controller;
}

export function parseSpatialOperationComparison(
  value: unknown,
): SpatialOperationComparison | null {
  const source = record(value);
  const snapshot = record(source?.world_snapshot);
  const alternatives = Array.isArray(source?.alternatives)
    ? source.alternatives.map(parseAlternative)
    : [];
  const sharedMetrics = Array.isArray(source?.shared_metrics)
    ? source.shared_metrics.map(parseMetricDefinition)
    : [];
  const controlAudit = parseControlAudit(source?.control_audit);
  if (
    source?.schema !== OPERATION_COMPARISON_SCHEMA ||
    !text(snapshot?.id) ||
    !sha256(snapshot?.sha256) ||
    !text(source?.site_model_id) ||
    !text(source?.target_entity_id) ||
    typeof source?.same_task_type !== "boolean" ||
    !controlAudit ||
    alternatives.length < 2 ||
    alternatives.length > MAX_OPERATION_COMPARISON_ALTERNATIVES ||
    alternatives.some((alternative) => alternative === null) ||
    sharedMetrics.some((metric) => metric === null)
  ) {
    return null;
  }
  const completeAlternatives = alternatives as SpatialOperationAlternative[];
  if (
    new Set(completeAlternatives.map((row) => row.operation_run_id)).size !==
    completeAlternatives.length
  ) {
    return null;
  }
  return {
    schema: OPERATION_COMPARISON_SCHEMA,
    world_snapshot: {
      id: snapshot.id as string,
      sha256: snapshot.sha256 as string,
    },
    site_model_id: source.site_model_id as string,
    target_entity_id: source.target_entity_id as string,
    same_task_type: source.same_task_type,
    control_audit: controlAudit,
    shared_metrics:
      sharedMetrics as SpatialOperationComparison["shared_metrics"],
    alternatives: completeAlternatives,
  };
}

function parseControlAudit(
  value: unknown,
): SpatialOperationComparison["control_audit"] | null {
  const source = record(value);
  const status = source?.status;
  const missing = stringArray(source?.missing_operation_run_ids);
  const different = stringArray(source?.different_dimensions);
  if (
    source?.schema !== OPERATION_COMPARISON_CONTROL_AUDIT_SCHEMA ||
    (status !== "identical" &&
      status !== "different" &&
      status !== "incomplete") ||
    typeof source.controlled !== "boolean" ||
    !missing ||
    !different ||
    (status === "identical" &&
      (!source.controlled || missing.length > 0 || different.length > 0)) ||
    (status === "different" &&
      (source.controlled || missing.length > 0 || different.length === 0)) ||
    (status === "incomplete" &&
      (source.controlled || missing.length === 0 || different.length > 0))
  ) {
    return null;
  }
  return {
    schema: OPERATION_COMPARISON_CONTROL_AUDIT_SCHEMA,
    status,
    controlled: source.controlled,
    missing_operation_run_ids: missing,
    different_dimensions: different,
  };
}

function parseAlternative(value: unknown): SpatialOperationAlternative | null {
  const source = record(value);
  const outcome = parseSpatialOutcome(source?.spatial_outcome);
  const metrics = Array.isArray(source?.metrics)
    ? source.metrics.map(parseMetric)
    : [];
  const status = source?.status;
  const evaluation = source?.metric_evaluation_status;
  const policy = parsePolicy(source?.policy);
  const controller = parseController(source?.controller);
  const inferenceCount = optionalCount(source?.inference_count);
  const evidenceManifestHash = optionalHash(source?.evidence_manifest_sha256);
  if (
    !text(source?.operation_run_id) ||
    !nullableText(source?.operation_name) ||
    !nullableText(source?.operation_display_name) ||
    (status !== "succeeded" && status !== "failed") ||
    !text(source?.task_type) ||
    !text(source?.task_id) ||
    (evaluation !== null &&
      evaluation !== "passed" &&
      evaluation !== "failed") ||
    metrics.some((metric) => metric === null) ||
    !outcome ||
    (source?.controller !== null && !controller) ||
    (source?.policy !== null && !policy) ||
    (source?.inference_count !== null && inferenceCount === null) ||
    (source?.evidence_manifest_sha256 !== null && !evidenceManifestHash)
  ) {
    return null;
  }
  return {
    operation_run_id: source.operation_run_id as string,
    operation_name: source.operation_name as string | null,
    operation_display_name: source.operation_display_name as string | null,
    status,
    task_type: source.task_type as string,
    task_id: source.task_id as string,
    metric_evaluation_status: evaluation,
    metrics: metrics as SpatialOperationMetric[],
    spatial_outcome: outcome,
    controller,
    policy,
    inference_count: inferenceCount,
    evidence_manifest_sha256: evidenceManifestHash,
  };
}

function parseController(
  value: unknown,
): SpatialOperationAlternative["controller"] {
  if (value === null) return null;
  const source = record(value);
  return text(source?.name) && nullableText(source?.version)
    ? { name: source.name, version: source.version }
    : null;
}

function parseMetric(value: unknown): SpatialOperationMetric | null {
  const source = record(value);
  if (
    !text(source?.name) ||
    !text(source?.display_name) ||
    !text(source?.unit) ||
    !finite(source?.value) ||
    typeof source?.passed !== "boolean" ||
    !optionalFinite(source.minimum) ||
    !optionalFinite(source.maximum)
  ) {
    return null;
  }
  return {
    name: source.name as string,
    display_name: source.display_name as string,
    unit: source.unit as string,
    value: source.value as number,
    passed: source.passed,
    ...(source.minimum === undefined
      ? {}
      : { minimum: source.minimum as number }),
    ...(source.maximum === undefined
      ? {}
      : { maximum: source.maximum as number }),
  };
}

function parseMetricDefinition(value: unknown) {
  const source = record(value);
  return text(source?.name) && text(source?.display_name) && text(source?.unit)
    ? {
        name: source.name as string,
        display_name: source.display_name as string,
        unit: source.unit as string,
      }
    : null;
}

function parsePolicy(value: unknown): SpatialOperationAlternative["policy"] {
  if (value === null) return null;
  const source = record(value);
  return text(source?.name) &&
    text(source?.version) &&
    sha256(source?.checkpoint_sha256) &&
    sha256(source?.configuration_sha256)
    ? {
        name: source.name as string,
        version: source.version as string,
        checkpoint_sha256: source.checkpoint_sha256 as string,
        configuration_sha256: source.configuration_sha256 as string,
      }
    : null;
}

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

function nullableText(value: unknown): value is string | null {
  return value === null || text(value);
}

function sha256(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function optionalFinite(value: unknown): boolean {
  return value === undefined || finite(value);
}

function optionalCount(value: unknown): number | null {
  return Number.isInteger(value) && (value as number) >= 0
    ? (value as number)
    : null;
}

function optionalHash(value: unknown): string | null {
  return value === null ? null : sha256(value) ? value : null;
}

function stringArray(value: unknown): string[] | null {
  return Array.isArray(value) && value.every(text) ? value : null;
}
