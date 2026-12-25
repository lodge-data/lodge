import type { EntityOperationType } from "@/modules/operations/entityAttentionApi";
import { coursesOfAction, type CourseOfAction } from "../courseOfAction";
import type {
  GeoTrackPosition,
  GeoTrackScene,
  GeoTrackTrail,
} from "./geoTracks";

export interface GeoActionSimulation {
  actionEntityId: string;
  label: string;
  startEpochSeconds: number;
  endEpochSeconds: number;
  courses: CourseOfAction[];
}

export interface GeoProjectedEntityState {
  planLabel: string;
  properties: Record<string, unknown>;
}

const SIMULATION_DAY_START_HOUR = 7;
const SIMULATION_DAY_END_HOUR = 19;

export function actionSimulationForOperation(
  actionEntityId: string,
  operations: readonly EntityOperationType[],
  operationId: string,
): GeoActionSimulation | null {
  const courses = coursesOfAction(operations);
  const selected = courses.find((course) => course.operationId === operationId);
  if (!selected) return null;
  const grouped = courses.filter(
    (course) => course.simulationGroupId === selected.simulationGroupId,
  );
  const scheduled = grouped.filter(
    (course) =>
      course.scheduledStartEpochSeconds !== null &&
      course.scheduledEndEpochSeconds !== null,
  );
  if (scheduled.length !== grouped.length || scheduled.length === 0)
    return null;

  const firstStart = Math.min(
    ...scheduled.map((course) => course.scheduledStartEpochSeconds!),
  );
  const lastEnd = Math.max(
    ...scheduled.map((course) => course.scheduledEndEpochSeconds!),
  );
  const day = new Date(firstStart * 1_000);
  const dayStart = new Date(day);
  dayStart.setHours(SIMULATION_DAY_START_HOUR, 0, 0, 0);
  const dayEnd = new Date(day);
  dayEnd.setHours(SIMULATION_DAY_END_HOUR, 0, 0, 0);

  return {
    actionEntityId,
    label: selected.name.split(/\s*·\s*/, 1)[0] || selected.name,
    startEpochSeconds: Math.min(firstStart, dayStart.getTime() / 1_000),
    endEpochSeconds: Math.max(lastEnd, dayEnd.getTime() / 1_000),
    courses: grouped,
  };
}

/** Resolve the state a planned resource has at the visible simulation time.
 *
 * Operations own the state declarations. The map merely applies the initial
 * state and each completed stop's replacement properties in schedule order,
 * so load manifests, remaining capacity, equipment, or any other resource
 * facts can use the same projection contract. */
export function projectedEntityState(
  simulation: GeoActionSimulation | null,
  entityId: string,
  atEpochSeconds: number,
): GeoProjectedEntityState | null {
  if (!simulation) return null;
  const course = simulation.courses.find((candidate) =>
    candidate.resources.some((resource) => resource.id === entityId),
  );
  if (!course || Object.keys(course.initialResourceState).length === 0) {
    return null;
  }
  const state = { ...course.initialResourceState };
  const start = course.scheduledStartEpochSeconds;
  const end = course.scheduledEndEpochSeconds;
  if (start !== null && end !== null && end > start) {
    const schedule = scheduledRoute(course, start, end);
    course.stops.forEach((stop, index) => {
      const completedAt = schedule.stopDeparturesEpochSeconds[index];
      if (completedAt !== undefined && completedAt <= atEpochSeconds) {
        Object.assign(state, stop.resourceStateAfter);
      }
    });
  }
  return { planLabel: simulation.label, properties: state };
}

export function buildGeoSimulationScene(
  courses: readonly CourseOfAction[],
  simulation: GeoActionSimulation | null,
): GeoTrackScene | null {
  if (!simulation || courses.length === 0) return null;
  const trails = courses.flatMap((course) => courseTrails(course, simulation));
  if (trails.length === 0) return null;
  return {
    windowStartEpochSeconds: simulation.startEpochSeconds,
    windowEndEpochSeconds: simulation.endEpochSeconds,
    trails,
    suppliedPaths: [],
    fixes: [],
    incomplete: [],
    outOfRangePoints: 0,
  };
}

function courseTrails(
  course: CourseOfAction,
  simulation: GeoActionSimulation,
): GeoTrackTrail[] {
  const start = course.scheduledStartEpochSeconds;
  const end = course.scheduledEndEpochSeconds;
  if (
    start === null ||
    end === null ||
    end <= start ||
    course.route.length < 2
  ) {
    return [];
  }
  const schedule = scheduledRoute(course, start, end);
  const path: GeoTrackPosition[] = [
    course.route[0]!,
    ...schedule.path,
    course.route[course.route.length - 1]!,
  ];
  const stamps = [
    simulation.startEpochSeconds,
    ...schedule.epochSeconds,
    simulation.endEpochSeconds,
  ];
  return course.resources.map((resource) => ({
    entityId: resource.id,
    entityName: resource.name,
    entityType: resource.entityType,
    sourceKey: `planned:simulation:${course.operationId}`,
    provenance: "planned",
    path,
    timestamps: stamps.map((stamp) => stamp - simulation.startEpochSeconds),
    epochSeconds: stamps,
  }));
}

function scheduledRoute(
  course: CourseOfAction,
  startEpochSeconds: number,
  endEpochSeconds: number,
): {
  path: [number, number][];
  epochSeconds: number[];
  stopDeparturesEpochSeconds: number[];
} {
  const route = course.route;
  const cumulative = [0];
  for (let index = 1; index < route.length; index += 1) {
    cumulative.push(
      cumulative[index - 1]! + distance(route[index - 1]!, route[index]!),
    );
  }
  const total = cumulative[cumulative.length - 1] || 1;
  const stopIndexes: Array<{ index: number; serviceSeconds: number }> = [];
  let lowerBound = 0;
  for (const stop of course.stops) {
    let nearest = lowerBound;
    let nearestDistance = Number.POSITIVE_INFINITY;
    for (let index = lowerBound; index < route.length; index += 1) {
      const candidate = distance(route[index]!, stop.location);
      if (candidate < nearestDistance) {
        nearest = index;
        nearestDistance = candidate;
      }
    }
    stopIndexes.push({
      index: nearest,
      serviceSeconds: stop.serviceMinutes * 60,
    });
    lowerBound = nearest;
  }
  const serviceSeconds = stopIndexes.reduce(
    (sum, stop) => sum + stop.serviceSeconds,
    0,
  );
  const movementSeconds = Math.max(
    0,
    endEpochSeconds - startEpochSeconds - serviceSeconds,
  );
  const path: [number, number][] = [];
  const epochSeconds: number[] = [];
  const stopDeparturesEpochSeconds: number[] = [];
  const serviceByRouteIndex = new Map<number, number[]>();
  for (const stop of stopIndexes) {
    const serviceAtIndex = serviceByRouteIndex.get(stop.index) ?? [];
    serviceAtIndex.push(stop.serviceSeconds);
    serviceByRouteIndex.set(stop.index, serviceAtIndex);
  }
  let completedServiceSeconds = 0;
  for (let index = 0; index < route.length; index += 1) {
    const arrival =
      startEpochSeconds +
      (movementSeconds * cumulative[index]!) / total +
      completedServiceSeconds;
    path.push(route[index]!);
    epochSeconds.push(arrival);
    for (const serviceSecondsAtStop of serviceByRouteIndex.get(index) ?? []) {
      completedServiceSeconds += serviceSecondsAtStop;
      path.push(route[index]!);
      epochSeconds.push(
        startEpochSeconds +
          (movementSeconds * cumulative[index]!) / total +
          completedServiceSeconds,
      );
      stopDeparturesEpochSeconds.push(epochSeconds[epochSeconds.length - 1]!);
    }
  }
  return { path, epochSeconds, stopDeparturesEpochSeconds };
}

function distance(
  [leftLon, leftLat]: readonly [number, number],
  [rightLon, rightLat]: readonly [number, number],
): number {
  const meanLatitude = ((leftLat + rightLat) / 2) * (Math.PI / 180);
  const x = (rightLon - leftLon) * Math.cos(meanLatitude);
  const y = rightLat - leftLat;
  return Math.hypot(x, y);
}
