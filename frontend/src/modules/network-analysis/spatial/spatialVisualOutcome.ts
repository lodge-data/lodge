import type { SpatialOutcome, SpatialOutcomeSample } from "./spatialOutcome";

const MAX_ABSOLUTE_POSITION_M = 1_000_000;

export interface SpatialOutcomeNodeTrajectory {
  node_path: string[];
  samples: SpatialOutcomeSample[];
  /** First governed pose, retained in replay state so the renderer can
   * calibrate an arbitrary GLB bind frame without assuming one fixed exporter
   * basis. This field is derived after parsing and is never trusted from the
   * external outcome payload. */
  reference_sample?: SpatialOutcomeSample;
}

export interface SpatialOutcomeArticulation {
  entity_id: string;
  nodes: SpatialOutcomeNodeTrajectory[];
}

export interface SpatialSensorViewSample extends SpatialOutcomeSample {
  orientation_quaternion_xyzw: [number, number, number, number];
  horizontal_field_of_view_degrees: number;
  vertical_field_of_view_degrees: number;
  range_m: number;
}

export interface SpatialSensorView {
  observer_entity_id: string;
  local_forward_xyz: [number, number, number];
  samples: SpatialSensorViewSample[];
}

export interface SpatialContactEvent {
  offset_seconds: number;
  entity_ids: [string, string];
  position_m: [number, number, number];
  normal_xyz: [number, number, number] | null;
  impulse_newton_seconds: number | null;
  kind: "contact" | "collision" | "grasp" | "proximity";
}

export interface SpatialVisualState {
  articulations: SpatialOutcomeArticulation[];
  sensor_views: Array<{
    observer_entity_id: string;
    local_forward_xyz: [number, number, number];
    sample: SpatialSensorViewSample;
  }>;
  contacts: SpatialContactEvent[];
}

export function parseVisualOutcome(
  source: Record<string, unknown>,
  duration: number,
): Pick<SpatialOutcome, "articulations" | "sensor_views" | "contacts"> | null {
  const articulations = Array.isArray(source.articulations)
    ? source.articulations.map(parseArticulation)
    : [];
  const sensorViews = Array.isArray(source.sensor_views)
    ? source.sensor_views.map(parseSensorView)
    : [];
  const contacts = Array.isArray(source.contacts)
    ? source.contacts.map(parseContact)
    : [];
  if (
    articulations.length > 16 ||
    sensorViews.length > 32 ||
    contacts.length > 2048 ||
    [...articulations, ...sensorViews, ...contacts].some(
      (item) => item === null,
    )
  )
    return null;
  const typedArticulations = articulations as SpatialOutcomeArticulation[];
  const typedViews = sensorViews as SpatialSensorView[];
  const typedContacts = contacts as SpatialContactEvent[];
  if (
    new Set(typedArticulations.map((item) => item.entity_id)).size !==
      typedArticulations.length ||
    new Set(typedViews.map((item) => item.observer_entity_id)).size !==
      typedViews.length ||
    typedArticulations.some((item) =>
      item.nodes.some((node) => !completeSamples(node.samples, duration)),
    ) ||
    typedViews.some((item) => !completeSamples(item.samples, duration)) ||
    typedContacts.some((item) => item.offset_seconds > duration)
  )
    return null;
  return {
    articulations: typedArticulations,
    sensor_views: typedViews,
    contacts: typedContacts,
  };
}

export function spatialOutcomeVisualState(
  outcome: SpatialOutcome,
  offsetSeconds: number,
): SpatialVisualState | null {
  if (outcome.schema !== "lodge.spatial-outcome.v2") return null;
  return {
    articulations: (outcome.articulations ?? []).map((articulation) => ({
      entity_id: articulation.entity_id,
      nodes: articulation.nodes.map((node) => ({
        node_path: node.node_path,
        reference_sample: node.samples[0],
        samples: [interpolatePose(node.samples, offsetSeconds)],
      })),
    })),
    sensor_views: (outcome.sensor_views ?? []).map((view) => ({
      observer_entity_id: view.observer_entity_id,
      local_forward_xyz: view.local_forward_xyz,
      sample: interpolateSensorView(view.samples, offsetSeconds),
    })),
    contacts: (outcome.contacts ?? []).filter(
      (contact) =>
        contact.offset_seconds <= offsetSeconds &&
        offsetSeconds - contact.offset_seconds <= 0.25,
    ),
  };
}

function parseArticulation(value: unknown): SpatialOutcomeArticulation | null {
  const source = record(value);
  const entityId = text(source?.entity_id);
  const nodes = Array.isArray(source?.nodes)
    ? source.nodes.map(parseNodeTrajectory)
    : [];
  if (
    !entityId ||
    nodes.length < 1 ||
    nodes.length > 96 ||
    nodes.some((node) => !node)
  )
    return null;
  const typed = nodes as SpatialOutcomeNodeTrajectory[];
  const keys = typed.map((node) => node.node_path.join("/"));
  return new Set(keys).size === keys.length
    ? { entity_id: entityId, nodes: typed }
    : null;
}

function parseNodeTrajectory(
  value: unknown,
): SpatialOutcomeNodeTrajectory | null {
  const source = record(value);
  const path = source?.node_path;
  const samples = Array.isArray(source?.samples)
    ? source.samples.map(parsePose)
    : [];
  return validNodePath(path) &&
    samples.length >= 2 &&
    samples.length <= 240 &&
    samples.every((sample) => sample?.orientation_quaternion_xyzw)
    ? { node_path: path, samples: samples as SpatialOutcomeSample[] }
    : null;
}

function validNodePath(value: unknown): value is string[] {
  return (
    Array.isArray(value) &&
    value.length > 0 &&
    value.length <= 32 &&
    value.every(
      (segment) =>
        typeof segment === "string" &&
        segment.length > 0 &&
        segment.length <= 128 &&
        segment !== "." &&
        segment !== ".." &&
        !segment.includes("/"),
    )
  );
}

function parseSensorView(value: unknown): SpatialSensorView | null {
  const source = record(value);
  const observerId = text(source?.observer_entity_id);
  const localForward = vector(source?.local_forward_xyz, 3);
  const samples = Array.isArray(source?.samples)
    ? source.samples.map(parseSensorSample)
    : [];
  return observerId &&
    localForward &&
    normalized(localForward) &&
    samples.length >= 2 &&
    samples.length <= 240 &&
    samples.every(Boolean)
    ? {
        observer_entity_id: observerId,
        local_forward_xyz: localForward as [number, number, number],
        samples: samples as SpatialSensorViewSample[],
      }
    : null;
}

function parseSensorSample(value: unknown): SpatialSensorViewSample | null {
  const source = record(value);
  const base = parsePose(value);
  const horizontal = finite(source?.horizontal_field_of_view_degrees);
  const vertical = finite(source?.vertical_field_of_view_degrees);
  const range = finite(source?.range_m);
  return base?.orientation_quaternion_xyzw &&
    horizontal !== null &&
    horizontal > 0 &&
    horizontal < 180 &&
    vertical !== null &&
    vertical > 0 &&
    vertical < 180 &&
    range !== null &&
    range > 0 &&
    range <= MAX_ABSOLUTE_POSITION_M
    ? {
        ...base,
        orientation_quaternion_xyzw: base.orientation_quaternion_xyzw,
        horizontal_field_of_view_degrees: horizontal,
        vertical_field_of_view_degrees: vertical,
        range_m: range,
      }
    : null;
}

function parseContact(value: unknown): SpatialContactEvent | null {
  const source = record(value);
  const offset = finite(source?.offset_seconds);
  const ids = source?.entity_ids;
  const position = vector(source?.position_m, 3);
  const normal =
    source?.normal_xyz == null ? null : vector(source.normal_xyz, 3);
  const impulse =
    source?.impulse_newton_seconds == null
      ? null
      : finite(source.impulse_newton_seconds);
  const kind = source?.kind;
  return offset !== null &&
    offset >= 0 &&
    Array.isArray(ids) &&
    ids.length === 2 &&
    ids.every((id) => text(id)) &&
    ids[0] !== ids[1] &&
    position &&
    boundedPosition(position) &&
    (normal === null || normalized(normal)) &&
    (impulse === null || (impulse >= 0 && impulse <= 1_000_000_000)) &&
    (kind === "contact" ||
      kind === "collision" ||
      kind === "grasp" ||
      kind === "proximity")
    ? {
        offset_seconds: offset,
        entity_ids: ids as [string, string],
        position_m: position as [number, number, number],
        normal_xyz: normal as [number, number, number] | null,
        impulse_newton_seconds: impulse,
        kind,
      }
    : null;
}

function parsePose(value: unknown): SpatialOutcomeSample | null {
  const source = record(value);
  const offset = finite(source?.offset_seconds);
  const position = vector(source?.position_m, 3);
  const orientation =
    source?.orientation_quaternion_xyzw == null
      ? null
      : vector(source.orientation_quaternion_xyzw, 4);
  return offset !== null &&
    offset >= 0 &&
    position &&
    boundedPosition(position) &&
    (orientation === null || normalized(orientation))
    ? {
        offset_seconds: offset,
        position_m: position as [number, number, number],
        orientation_quaternion_xyzw: orientation as
          [number, number, number, number] | null,
      }
    : null;
}

function interpolateSensorView(
  samples: SpatialSensorViewSample[],
  offsetSeconds: number,
): SpatialSensorViewSample {
  const pose = interpolatePose(samples, offsetSeconds);
  if (offsetSeconds <= samples[0]!.offset_seconds) return samples[0]!;
  const last = samples[samples.length - 1]!;
  if (offsetSeconds >= last.offset_seconds) return last;
  const [left, right, ratio] = interpolationWindow(samples, offsetSeconds);
  return {
    ...pose,
    orientation_quaternion_xyzw: pose.orientation_quaternion_xyzw!,
    horizontal_field_of_view_degrees: mix(
      left.horizontal_field_of_view_degrees,
      right.horizontal_field_of_view_degrees,
      ratio,
    ),
    vertical_field_of_view_degrees: mix(
      left.vertical_field_of_view_degrees,
      right.vertical_field_of_view_degrees,
      ratio,
    ),
    range_m: mix(left.range_m, right.range_m, ratio),
  };
}

function interpolatePose(
  samples: SpatialOutcomeSample[],
  offsetSeconds: number,
): SpatialOutcomeSample {
  if (offsetSeconds <= samples[0]!.offset_seconds) return samples[0]!;
  const last = samples[samples.length - 1]!;
  if (offsetSeconds >= last.offset_seconds) return last;
  const [left, right, ratio] = interpolationWindow(samples, offsetSeconds);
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

function interpolationWindow<T extends { offset_seconds: number }>(
  samples: T[],
  offsetSeconds: number,
): [T, T, number] {
  const rightIndex = samples.findIndex(
    (sample) => sample.offset_seconds >= offsetSeconds,
  );
  const left = samples[rightIndex - 1]!;
  const right = samples[rightIndex]!;
  return [
    left,
    right,
    (offsetSeconds - left.offset_seconds) /
      (right.offset_seconds - left.offset_seconds),
  ];
}

function completeSamples(
  samples: readonly { offset_seconds: number }[],
  duration: number,
): boolean {
  return (
    samples[0]?.offset_seconds === 0 &&
    Math.abs(samples[samples.length - 1]!.offset_seconds - duration) <= 1e-6 &&
    samples.every(
      (sample, index) =>
        index === 0 ||
        sample.offset_seconds > samples[index - 1]!.offset_seconds,
    )
  );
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
  const aligned = dot < 0 ? right.map((component) => -component) : right;
  const mixed = mixVector(left, aligned as number[], ratio);
  const magnitude = Math.hypot(...mixed);
  return mixed.map((component) => component / magnitude) as [
    number,
    number,
    number,
    number,
  ];
}

function mixVector<T extends readonly number[]>(
  left: T,
  right: readonly number[],
  ratio: number,
): T {
  return left.map((value, index) =>
    mix(value, right[index]!, ratio),
  ) as unknown as T;
}

function mix(left: number, right: number, ratio: number): number {
  return left + (right - left) * ratio;
}

function boundedPosition(value: number[]): boolean {
  return value.every(
    (component) => Math.abs(component) <= MAX_ABSOLUTE_POSITION_M,
  );
}

function normalized(value: number[]): boolean {
  return Math.abs(Math.hypot(...value) - 1) <= 1e-3;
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

function text(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}
