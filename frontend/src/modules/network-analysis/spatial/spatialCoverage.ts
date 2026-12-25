import { defineSourceText } from "@/lib/i18n";

export type SpatialCoverageCellState = "free" | "occupied" | "uncertain";

export interface SpatialCoverageCell {
  index: [number, number, number];
  center_m: [number, number, number];
  state: SpatialCoverageCellState;
  occupancy_probability: number;
  confidence: number;
  observation_count: number;
  free_observation_count: number;
  occupied_observation_count: number;
  first_observed_at: string;
  last_observed_at: string;
}

export interface SpatialCoverageFrontier {
  index: [number, number, number];
  center_m: [number, number, number];
  confidence: number;
  unknown_face_count: number;
}

export interface SpatialCoverageObserverTrack {
  observer_entity_id: string;
  source_operation_run_id: string;
  sample_count: number;
  samples: Array<{
    observed_at: string;
    position_m: [number, number, number];
  }>;
}

export interface SpatialCoverageProjection {
  algorithm: "lodge.coverage-occupancy.v1";
  site_model_id: string;
  frame_entity_id: string;
  resolution_m: number;
  source_evidence_hash: string;
  projection_hash: string;
  ray_count: number;
  cell_update_count: number;
  cell_count: number;
  frontier_count: number;
  cells: SpatialCoverageCell[];
  frontiers: SpatialCoverageFrontier[];
  observer_tracks: SpatialCoverageObserverTrack[];
}

const CELL_STATES = new Set<SpatialCoverageCellState>([
  "free",
  "occupied",
  "uncertain",
]);

export function parseSpatialCoverageProjection(
  value: unknown,
): SpatialCoverageProjection {
  const record = asRecord(value);
  if (record.algorithm !== "lodge.coverage-occupancy.v1") invalid();
  const resolution = finiteRange(record.resolution_m, 0.02, 2);
  const cells = asArray(record.cells).map((cell) => parseCell(cell));
  const frontiers = asArray(record.frontiers).map((frontier) =>
    parseFrontier(frontier),
  );
  const observerTracks = asArray(record.observer_tracks).map((track) =>
    parseObserverTrack(track),
  );
  const cellCount = integer(record.cell_count, 0);
  const frontierCount = integer(record.frontier_count, 0);
  if (cellCount !== cells.length || frontierCount !== frontiers.length)
    invalid();

  cells.forEach((cell) =>
    validateCenter(cell.index, cell.center_m, resolution),
  );
  frontiers.forEach((frontier) =>
    validateCenter(frontier.index, frontier.center_m, resolution),
  );

  const cellStates = new Map(
    cells.map((cell) => [indexKey(cell.index), cell.state] as const),
  );
  if (cellStates.size !== cells.length) invalid();
  const frontierKeys = new Set<string>();
  for (const frontier of frontiers) {
    const key = indexKey(frontier.index);
    if (frontierKeys.has(key) || cellStates.get(key) !== "free") invalid();
    frontierKeys.add(key);
  }
  const trackKeys = new Set<string>();
  for (const track of observerTracks) {
    const key = `${track.observer_entity_id}:${track.source_operation_run_id}`;
    if (trackKeys.has(key)) invalid();
    trackKeys.add(key);
  }

  return {
    algorithm: "lodge.coverage-occupancy.v1",
    site_model_id: nonemptyString(record.site_model_id),
    frame_entity_id: nonemptyString(record.frame_entity_id),
    resolution_m: resolution,
    source_evidence_hash: sha256(record.source_evidence_hash),
    projection_hash: sha256(record.projection_hash),
    ray_count: integer(record.ray_count, 0),
    cell_update_count: integer(record.cell_update_count, 0),
    cell_count: cellCount,
    frontier_count: frontierCount,
    cells,
    frontiers,
    observer_tracks: observerTracks,
  };
}

export function spatialCoverageCounts(projection: SpatialCoverageProjection) {
  const counts = { free: 0, occupied: 0, uncertain: 0 };
  projection.cells.forEach((cell) => {
    counts[cell.state] += 1;
  });
  return counts;
}

function parseCell(value: unknown): SpatialCoverageCell {
  const record = asRecord(value);
  const state = record.state;
  if (
    typeof state !== "string" ||
    !CELL_STATES.has(state as SpatialCoverageCellState)
  )
    invalid();
  const observationCount = integer(record.observation_count, 1);
  const freeCount = integer(record.free_observation_count, 0);
  const occupiedCount = integer(record.occupied_observation_count, 0);
  if (freeCount + occupiedCount !== observationCount) invalid();
  const firstObservedAt = timestamp(record.first_observed_at);
  const lastObservedAt = timestamp(record.last_observed_at);
  if (Date.parse(firstObservedAt) > Date.parse(lastObservedAt)) invalid();
  return {
    index: integerVector(record.index),
    center_m: finiteVector(record.center_m),
    state: state as SpatialCoverageCellState,
    occupancy_probability: finiteRange(record.occupancy_probability, 0, 1),
    confidence: finiteRange(record.confidence, 0, 1),
    observation_count: observationCount,
    free_observation_count: freeCount,
    occupied_observation_count: occupiedCount,
    first_observed_at: firstObservedAt,
    last_observed_at: lastObservedAt,
  };
}

function parseFrontier(value: unknown): SpatialCoverageFrontier {
  const record = asRecord(value);
  return {
    index: integerVector(record.index),
    center_m: finiteVector(record.center_m),
    confidence: finiteRange(record.confidence, 0, 1),
    unknown_face_count: integer(record.unknown_face_count, 1, 6),
  };
}

function parseObserverTrack(value: unknown): SpatialCoverageObserverTrack {
  const record = asRecord(value);
  const samples = asArray(record.samples).map((sample) => {
    const sampleRecord = asRecord(sample);
    return {
      observed_at: timestamp(sampleRecord.observed_at),
      position_m: finiteVector(sampleRecord.position_m),
    };
  });
  if (integer(record.sample_count, 0) !== samples.length) invalid();
  for (let index = 1; index < samples.length; index += 1) {
    if (
      Date.parse(samples[index - 1]!.observed_at) >
      Date.parse(samples[index]!.observed_at)
    )
      invalid();
  }
  return {
    observer_entity_id: nonemptyString(record.observer_entity_id),
    source_operation_run_id: nonemptyString(record.source_operation_run_id),
    sample_count: samples.length,
    samples,
  };
}

function asRecord(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) invalid();
  return value as Record<string, unknown>;
}

function asArray(value: unknown): unknown[] {
  if (!Array.isArray(value)) invalid();
  return value;
}

function finiteVector(value: unknown): [number, number, number] {
  const values = asArray(value);
  if (values.length !== 3) invalid();
  return values.map((item) => finiteRange(item, -1e9, 1e9)) as [
    number,
    number,
    number,
  ];
}

function integerVector(value: unknown): [number, number, number] {
  const values = asArray(value);
  if (values.length !== 3) invalid();
  return values.map((item) => integer(item, -1e9, 1e9)) as [
    number,
    number,
    number,
  ];
}

function finiteRange(value: unknown, minimum: number, maximum: number): number {
  if (
    typeof value !== "number" ||
    !Number.isFinite(value) ||
    value < minimum ||
    value > maximum
  )
    invalid();
  return value;
}

function integer(
  value: unknown,
  minimum: number,
  maximum = Number.MAX_SAFE_INTEGER,
): number {
  if (
    typeof value !== "number" ||
    !Number.isSafeInteger(value) ||
    value < minimum ||
    value > maximum
  )
    invalid();
  return value;
}

function nonemptyString(value: unknown): string {
  if (typeof value !== "string" || value.length === 0) invalid();
  return value;
}

function sha256(value: unknown): string {
  const text = nonemptyString(value);
  if (!/^[0-9a-f]{64}$/.test(text)) invalid();
  return text;
}

function timestamp(value: unknown): string {
  const text = nonemptyString(value);
  if (!Number.isFinite(Date.parse(text))) invalid();
  return text;
}

function indexKey(index: readonly number[]): string {
  return index.join(":");
}

function validateCenter(
  index: readonly number[],
  center: readonly number[],
  resolution: number,
): void {
  if (
    index.some(
      (value, axis) =>
        Math.abs(center[axis]! - (value + 0.5) * resolution) > 1e-6,
    )
  )
    invalid();
}

function invalid(): never {
  throw new Error(defineSourceText("The exploration map response is invalid."));
}
