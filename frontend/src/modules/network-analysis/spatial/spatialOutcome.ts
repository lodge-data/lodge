import type { OperationRunSummary } from "@/modules/approvals/api";
import { defineSourceText } from "@/lib/i18n";

import type { SpatialEntityPlacement } from "./spatialPlacements";
import {
  parseVisualOutcome,
  spatialOutcomeVisualState,
  type SpatialContactEvent,
  type SpatialOutcomeArticulation,
  type SpatialSensorView,
} from "./spatialVisualOutcome";

export { spatialOutcomeVisualState };
export type {
  SpatialContactEvent,
  SpatialOutcomeArticulation,
  SpatialOutcomeNodeTrajectory,
  SpatialSensorView,
  SpatialSensorViewSample,
  SpatialVisualState,
} from "./spatialVisualOutcome";

export const SPATIAL_OUTCOME_SCHEMA = "lodge.spatial-outcome.v1";
export const SPATIAL_VISUAL_OUTCOME_SCHEMA = "lodge.spatial-outcome.v2";
const MAX_DURATION_SECONDS = 3600;
const MAX_TRAJECTORIES = 16;
const MAX_SAMPLES_PER_TRAJECTORY = 240;
const MAX_ABSOLUTE_POSITION_M = 1_000_000;

export interface SpatialOutcomeSample {
  offset_seconds: number;
  position_m: [number, number, number];
  orientation_quaternion_xyzw?: [number, number, number, number] | null;
}

export interface SpatialOutcomeTrajectory {
  entity_id: string;
  samples: SpatialOutcomeSample[];
}

export interface SpatialOutcome {
  schema: typeof SPATIAL_OUTCOME_SCHEMA | typeof SPATIAL_VISUAL_OUTCOME_SCHEMA;
  frame_entity_id: string;
  duration_seconds: number;
  trajectories: SpatialOutcomeTrajectory[];
  articulations?: SpatialOutcomeArticulation[];
  sensor_views?: SpatialSensorView[];
  contacts?: SpatialContactEvent[];
}

export interface SpatialOutcomeReplay {
  snapshotId: string;
  label: string;
  outcome: SpatialOutcome;
}

export function spatialOutcomeReplay(
  run: OperationRunSummary,
): SpatialOutcomeReplay | null {
  const resourceTask = record(run.result?.resource_task);
  const externalTask = record(resourceTask?.external_task);
  const snapshotId = string(externalTask?.world_snapshot_id);
  const outcome = parseSpatialOutcome(externalTask?.spatial_outcome);
  if (!snapshotId || !outcome) return null;
  return {
    snapshotId,
    label:
      run.operation_display_name ??
      run.operation_name ??
      defineSourceText("Simulation"),
    outcome,
  };
}

export function parseSpatialOutcome(value: unknown): SpatialOutcome | null {
  const source = record(value);
  if (!source) return null;
  const schema = source.schema;
  const duration = finite(source.duration_seconds);
  const trajectories = Array.isArray(source.trajectories)
    ? source.trajectories.map(parseTrajectory)
    : [];
  if (
    (schema !== SPATIAL_OUTCOME_SCHEMA &&
      schema !== SPATIAL_VISUAL_OUTCOME_SCHEMA) ||
    !string(source.frame_entity_id) ||
    duration === null ||
    duration <= 0 ||
    duration > MAX_DURATION_SECONDS ||
    trajectories.length === 0 ||
    trajectories.length > MAX_TRAJECTORIES ||
    trajectories.some((trajectory) => trajectory === null) ||
    !completeTrajectories(trajectories as SpatialOutcomeTrajectory[], duration)
  ) {
    return null;
  }
  const visual =
    schema === SPATIAL_VISUAL_OUTCOME_SCHEMA
      ? parseVisualOutcome(source, duration)
      : null;
  if (
    (schema === SPATIAL_VISUAL_OUTCOME_SCHEMA && !visual) ||
    (schema === SPATIAL_OUTCOME_SCHEMA &&
      (source.articulations != null ||
        source.sensor_views != null ||
        source.contacts != null))
  )
    return null;
  return {
    schema,
    frame_entity_id: source.frame_entity_id as string,
    duration_seconds: duration,
    trajectories: trajectories as SpatialOutcomeTrajectory[],
    ...(visual ?? {}),
  };
}

export function spatialOutcomePlacements(
  baseline: readonly SpatialEntityPlacement[],
  outcome: SpatialOutcome,
  offsetSeconds: number,
): SpatialEntityPlacement[] {
  const trajectories = new Map(
    outcome.trajectories.map((trajectory) => [
      trajectory.entity_id,
      trajectory,
    ]),
  );
  return baseline.map((placement) => {
    const trajectory = trajectories.get(placement.entity_id);
    if (!trajectory) return placement;
    const sample = interpolateTrajectory(trajectory, offsetSeconds);
    return {
      ...placement,
      position: sample.position_m,
      orientation_degrees: sample.orientation_quaternion_xyzw
        ? quaternionToEulerDegrees(sample.orientation_quaternion_xyzw)
        : placement.orientation_degrees,
    };
  });
}

function parseTrajectory(value: unknown): SpatialOutcomeTrajectory | null {
  const source = record(value);
  const entityId = string(source?.entity_id);
  if (
    !entityId ||
    !Array.isArray(source?.samples) ||
    source.samples.length < 2 ||
    source.samples.length > MAX_SAMPLES_PER_TRAJECTORY
  )
    return null;
  const samples = source.samples.map(parseSample);
  if (samples.some((sample) => sample === null)) return null;
  return { entity_id: entityId, samples: samples as SpatialOutcomeSample[] };
}

function parseSample(value: unknown): SpatialOutcomeSample | null {
  const source = record(value);
  const offset = finite(source?.offset_seconds);
  const position = vector(source?.position_m, 3);
  const orientation =
    source?.orientation_quaternion_xyzw == null
      ? null
      : vector(source.orientation_quaternion_xyzw, 4);
  if (
    offset === null ||
    offset < 0 ||
    !position ||
    position.some(
      (component) => Math.abs(component) > MAX_ABSOLUTE_POSITION_M,
    ) ||
    (orientation === null && source?.orientation_quaternion_xyzw != null) ||
    (orientation !== null && !normalizedQuaternion(orientation))
  )
    return null;
  return {
    offset_seconds: offset,
    position_m: position as [number, number, number],
    orientation_quaternion_xyzw: orientation as
      [number, number, number, number] | null,
  };
}

function completeTrajectories(
  trajectories: readonly SpatialOutcomeTrajectory[],
  durationSeconds: number,
): boolean {
  const entityIds = trajectories.map((trajectory) => trajectory.entity_id);
  return (
    new Set(entityIds).size === entityIds.length &&
    trajectories.every(
      (trajectory) =>
        trajectory.samples[0]!.offset_seconds === 0 &&
        Math.abs(
          trajectory.samples[trajectory.samples.length - 1]!.offset_seconds -
            durationSeconds,
        ) <= 1e-6 &&
        trajectory.samples.every(
          (sample, index) =>
            index === 0 ||
            sample.offset_seconds >
              trajectory.samples[index - 1]!.offset_seconds,
        ),
    )
  );
}

function interpolateTrajectory(
  trajectory: SpatialOutcomeTrajectory,
  offsetSeconds: number,
): SpatialOutcomeSample {
  const samples = trajectory.samples;
  if (offsetSeconds <= samples[0]!.offset_seconds) return samples[0]!;
  const last = samples[samples.length - 1]!;
  if (offsetSeconds >= last.offset_seconds) return last;
  const rightIndex = samples.findIndex(
    (sample) => sample.offset_seconds >= offsetSeconds,
  );
  const left = samples[rightIndex - 1]!;
  const right = samples[rightIndex]!;
  const ratio =
    (offsetSeconds - left.offset_seconds) /
    (right.offset_seconds - left.offset_seconds);
  return {
    offset_seconds: offsetSeconds,
    position_m: mixVector(left.position_m, right.position_m, ratio),
    orientation_quaternion_xyzw:
      left.orientation_quaternion_xyzw && right.orientation_quaternion_xyzw
        ? mixQuaternion(
            left.orientation_quaternion_xyzw,
            right.orientation_quaternion_xyzw,
            ratio,
          )
        : (right.orientation_quaternion_xyzw ??
          left.orientation_quaternion_xyzw ??
          null),
  };
}

function quaternionToEulerDegrees([x, y, z, w]: [
  number,
  number,
  number,
  number,
]): [number, number, number] {
  const roll = Math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y));
  const pitch = Math.asin(Math.max(-1, Math.min(1, 2 * (w * y - z * x))));
  const yaw = Math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z));
  return [roll, pitch, yaw].map((radians) => (radians * 180) / Math.PI) as [
    number,
    number,
    number,
  ];
}

function normalizeQuaternion(
  value: [number, number, number, number],
): [number, number, number, number] {
  const magnitude = Math.hypot(...value);
  return value.map((component) => component / magnitude) as [
    number,
    number,
    number,
    number,
  ];
}

function mixQuaternion(
  left: [number, number, number, number],
  right: [number, number, number, number],
  ratio: number,
): [number, number, number, number] {
  const dot = left.reduce(
    (sum, component, index) => sum + component * right[index]!,
    0,
  );
  const alignedRight =
    dot < 0
      ? (right.map((component) => -component) as [
          number,
          number,
          number,
          number,
        ])
      : right;
  return normalizeQuaternion(mixVector(left, alignedRight, ratio));
}

function normalizedQuaternion(value: readonly number[]): boolean {
  return Math.abs(Math.hypot(...value) - 1) <= 1e-3;
}

function mixVector<T extends readonly number[]>(
  left: T,
  right: T,
  ratio: number,
): T {
  return left.map(
    (component, index) => component + (right[index]! - component) * ratio,
  ) as unknown as T;
}

function vector(value: unknown, length: number): number[] | null {
  return Array.isArray(value) &&
    value.length === length &&
    value.every((component) => finite(component) !== null)
    ? (value as number[])
    : null;
}

function finite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function string(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}
