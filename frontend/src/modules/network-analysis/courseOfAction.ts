import { defineSourceText } from "@/lib/i18n";
import type { EntityOperationType } from "@/modules/operations/entityAttentionApi";

export interface CourseOfAction {
  operationId: string;
  name: string;
  objective: string;
  durationMinutes: number;
  dependencies: string[];
  resources: Array<{
    id: string;
    name: string;
    entityType: string;
    available: boolean;
  }>;
  feasibility: "feasible" | "constrained" | "blocked";
  expectedRisk: "low" | "medium" | "high";
  confidence: number;
  assumptions: string[];
  route: [number, number][];
  stops: Array<{
    entityId: string;
    name: string;
    location: [number, number];
    serviceMinutes: number;
    resourceStateAfter: Record<string, unknown>;
  }>;
  initialResourceState: Record<string, unknown>;
  routeKind: "planned" | "alternative";
  routeSource: "osrm" | "persisted" | "configured";
  requiresApproval: boolean;
  simulationGroupId: string;
  scheduledStartEpochSeconds: number | null;
  scheduledEndEpochSeconds: number | null;
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return { ...(value as Record<string, unknown>) };
}

function instant(value: unknown): number | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const epochSeconds = Date.parse(value) / 1_000;
  return Number.isFinite(epochSeconds) ? epochSeconds : null;
}

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter(
        (item): item is string => typeof item === "string" && Boolean(item),
      )
    : [];
}

function route(value: unknown): [number, number][] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (point): point is [number, number] =>
      Array.isArray(point) &&
      point.length === 2 &&
      point.every(
        (coordinate) =>
          typeof coordinate === "number" && Number.isFinite(coordinate),
      ) &&
      Math.abs(point[0]) <= 180 &&
      Math.abs(point[1]) <= 90,
  );
}

function stops(value: unknown): CourseOfAction["stops"] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((candidate) => {
    if (
      !candidate ||
      typeof candidate !== "object" ||
      Array.isArray(candidate)
    ) {
      return [];
    }
    const stop = candidate as Record<string, unknown>;
    const location = route([stop.location])[0];
    if (!location) return [];
    return [
      {
        entityId: typeof stop.entity_id === "string" ? stop.entity_id : "",
        name:
          typeof stop.name === "string"
            ? stop.name
            : defineSourceText("Scheduled stop"),
        location,
        serviceMinutes:
          typeof stop.service_minutes === "number"
            ? Math.max(0, stop.service_minutes)
            : 0,
        resourceStateAfter: record(stop.resource_state_after),
      },
    ];
  });
}

export function courseOfAction(
  operation: EntityOperationType,
): CourseOfAction | null {
  const raw = operation.adapter_config?.course_of_action;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const value = raw as Record<string, unknown>;
  const resources = Array.isArray(value.resources)
    ? value.resources.flatMap((candidate) => {
        if (
          !candidate ||
          typeof candidate !== "object" ||
          Array.isArray(candidate)
        )
          return [];
        const resource = candidate as Record<string, unknown>;
        if (
          typeof resource.id !== "string" ||
          typeof resource.name !== "string"
        )
          return [];
        return [
          {
            id: resource.id,
            name: resource.name,
            entityType:
              typeof resource.entity_type === "string"
                ? resource.entity_type
                : "moving_resource",
            available: resource.available === true,
          },
        ];
      })
    : [];
  const feasibility = ["feasible", "constrained", "blocked"].includes(
    String(value.feasibility),
  )
    ? (value.feasibility as CourseOfAction["feasibility"])
    : "constrained";
  const expectedRisk = ["low", "medium", "high"].includes(
    String(value.expected_risk),
  )
    ? (value.expected_risk as CourseOfAction["expectedRisk"])
    : "medium";
  const scheduledStartEpochSeconds = instant(value.scheduled_start_at);
  const configuredEndEpochSeconds = instant(value.scheduled_end_at);
  const durationMinutes =
    typeof value.duration_minutes === "number"
      ? Math.max(0, value.duration_minutes)
      : 0;
  const parsed: CourseOfAction = {
    operationId: operation.id,
    name: operation.display_name || operation.name,
    objective:
      typeof value.objective === "string"
        ? value.objective
        : (operation.description ?? ""),
    durationMinutes,
    dependencies: strings(value.dependencies),
    resources,
    feasibility,
    expectedRisk,
    confidence:
      typeof value.confidence === "number"
        ? Math.max(0, Math.min(1, value.confidence))
        : 0,
    assumptions: strings(value.assumptions),
    route: route(value.route),
    stops: stops(value.stops),
    initialResourceState: record(value.initial_resource_state),
    routeKind: value.route_kind === "alternative" ? "alternative" : "planned",
    routeSource: value.route_source === "osrm" ? "osrm" : "configured",
    requiresApproval: operation.approval_policy?.requires_approval === true,
    simulationGroupId:
      typeof operation.adapter_config?.simulation_group_id === "string"
        ? operation.adapter_config.simulation_group_id
        : typeof operation.adapter_config?.plan_entity_id === "string"
          ? operation.adapter_config.plan_entity_id
          : operation.id,
    scheduledStartEpochSeconds,
    scheduledEndEpochSeconds:
      configuredEndEpochSeconds ??
      (scheduledStartEpochSeconds === null
        ? null
        : scheduledStartEpochSeconds + durationMinutes * 60),
  };
  return parsed;
}

export function coursesOfAction(
  operations: readonly EntityOperationType[],
): CourseOfAction[] {
  return operations.flatMap((operation) => {
    const parsed = courseOfAction(operation);
    return parsed ? [parsed] : [];
  });
}

function persistedRouteCourse(
  value: unknown,
  index = 0,
): CourseOfAction | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const routePlan = value as Record<string, unknown>;
  const geometry = routePlan.geometry;
  if (!geometry || typeof geometry !== "object" || Array.isArray(geometry))
    return null;
  const coordinates = route((geometry as Record<string, unknown>).coordinates);
  if (coordinates.length < 2) return null;
  const resource = routePlan.resource;
  const resourceRecord =
    resource && typeof resource === "object" && !Array.isArray(resource)
      ? (resource as Record<string, unknown>)
      : {};
  const resourceName =
    typeof resourceRecord.name === "string"
      ? resourceRecord.name
      : "Assigned resource";
  return {
    operationId:
      typeof routePlan.operation_run_id === "string"
        ? routePlan.operation_run_id
        : `persisted-${String(resourceRecord.id ?? resourceName)}-${index}`,
    name: defineSourceText("{value0} planned route", { value0: resourceName }),
    objective: "Approved road-network assignment",
    durationMinutes:
      typeof routePlan.duration_seconds === "number"
        ? Math.round(routePlan.duration_seconds / 60)
        : 0,
    dependencies: [],
    resources: [
      {
        id: String(resourceRecord.id ?? "resource"),
        name: resourceName,
        entityType:
          typeof resourceRecord.entity_type === "string"
            ? resourceRecord.entity_type
            : "moving_resource",
        available: true,
      },
    ],
    feasibility: "feasible",
    expectedRisk: "low",
    confidence: 1,
    assumptions: strings(routePlan.assumptions),
    route: coordinates,
    stops: stops(routePlan.stops),
    initialResourceState: record(routePlan.initial_resource_state),
    routeKind:
      routePlan.route_kind === "alternative" ? "alternative" : "planned",
    routeSource: "persisted",
    requiresApproval: false,
    simulationGroupId:
      typeof routePlan.plan_id === "string"
        ? routePlan.plan_id
        : `persisted-${index}`,
    scheduledStartEpochSeconds: instant(routePlan.scheduled_start_at),
    scheduledEndEpochSeconds: instant(routePlan.scheduled_end_at),
  };
}

export function persistedRouteCourses(value: unknown): CourseOfAction[] {
  if (!value || typeof value !== "object" || Array.isArray(value)) return [];
  const routePlan = value as Record<string, unknown>;
  if (Array.isArray(routePlan.routes)) {
    return routePlan.routes.flatMap((candidate, index) => {
      const parsed = persistedRouteCourse(candidate, index);
      return parsed ? [parsed] : [];
    });
  }
  const parsed = persistedRouteCourse(routePlan);
  return parsed ? [parsed] : [];
}
