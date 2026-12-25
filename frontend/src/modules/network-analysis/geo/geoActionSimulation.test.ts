import { describe, expect, it } from "vitest";

import type { EntityOperationType } from "@/modules/operations/entityAttentionApi";
import {
  actionSimulationForOperation,
  buildGeoSimulationScene,
  projectedEntityState,
} from "./geoActionSimulation";

function operation({
  id,
  name,
  resourceId,
  entityType,
  start,
  end,
}: {
  id: string;
  name: string;
  resourceId: string;
  entityType: string;
  start: string;
  end: string;
}): EntityOperationType {
  return {
    id,
    name: id,
    display_name: name,
    description: null,
    allowed_source_states: ["proposed"],
    resulting_state: "approved",
    parameter_schema: {},
    approval_policy: { requires_approval: true },
    adapter_config: {
      plan_entity_id: "plan-a",
      course_of_action: {
        objective: "Serve the opening",
        duration_minutes: 60,
        scheduled_start_at: start,
        scheduled_end_at: end,
        resources: [
          {
            id: resourceId,
            name: resourceId,
            entity_type: entityType,
            available: true,
          },
        ],
        initial_resource_state: {
          load_cases: 24,
          load_manifest: "Busch Light 16 · Athletic NA 8",
          completed_stops: 0,
        },
        route_source: "osrm",
        route: [
          [-87.93, 42.88],
          [-87.9, 43.02],
          [-87.88, 43.05],
        ],
        stops: [
          {
            entity_id: "account-1",
            name: "Account 1",
            location: [-87.9, 43.02],
            service_minutes: 15,
            resource_state_after: {
              load_cases: 0,
              load_manifest: "Empty",
              completed_stops: 1,
            },
          },
        ],
      },
    },
  };
}

describe("geo action simulation", () => {
  it("builds one controllable operating-day projection from every operation in the selected plan", () => {
    const operations = [
      operation({
        id: "delivery",
        name: "Plan A · Truck 18 opening load",
        resourceId: "truck-18",
        entityType: "live_vehicle",
        start: "2026-08-15T08:30:00-05:00",
        end: "2026-08-15T10:30:00-05:00",
      }),
      operation({
        id: "sales",
        name: "Plan A · Avery owner call",
        resourceId: "avery",
        entityType: "sales_rep",
        start: "2026-08-15T10:30:00-05:00",
        end: "2026-08-15T12:00:00-05:00",
      }),
    ];

    const simulation = actionSimulationForOperation(
      "harbor",
      operations,
      "sales",
    );
    expect(simulation).toMatchObject({
      actionEntityId: "harbor",
    });

    const scene = buildGeoSimulationScene(simulation!.courses, simulation);
    expect(scene?.trails.map((trail) => trail.entityId)).toEqual([
      "truck-18",
      "avery",
    ]);
    expect(scene?.trails.map((trail) => trail.entityType)).toEqual([
      "live_vehicle",
      "sales_rep",
    ]);
    expect(
      scene?.trails.every((trail) => trail.sourceKey.startsWith("planned:")),
    ).toBe(true);
    const truck = scene?.trails[0];
    const servicePointIndexes = truck?.path.flatMap((point, index) =>
      point[0] === -87.9 && point[1] === 43.02 ? [index] : [],
    );
    expect(servicePointIndexes).toHaveLength(2);
    expect(
      truck!.epochSeconds[servicePointIndexes![1]!]! -
        truck!.epochSeconds[servicePointIndexes![0]!]!,
    ).toBe(15 * 60);
    expect(scene?.windowStartEpochSeconds).toBe(
      Date.parse("2026-08-15T07:00:00-05:00") / 1_000,
    );
    expect(scene?.windowEndEpochSeconds).toBe(
      Date.parse("2026-08-15T19:00:00-05:00") / 1_000,
    );
  });

  it("does not offer a simulation when any grouped operation lacks a real schedule", () => {
    const unscheduled = operation({
      id: "delivery",
      name: "Plan A · Truck 18 opening load",
      resourceId: "truck-18",
      entityType: "live_vehicle",
      start: "2026-08-15T08:30:00-05:00",
      end: "2026-08-15T10:30:00-05:00",
    });
    delete (
      unscheduled.adapter_config.course_of_action as Record<string, unknown>
    ).scheduled_start_at;

    expect(
      actionSimulationForOperation("harbor", [unscheduled], "delivery"),
    ).toBeNull();
  });

  it("projects a resource manifest from the initial load through completed stops", () => {
    const delivery = operation({
      id: "delivery",
      name: "Plan A · Truck 18 opening load",
      resourceId: "truck-18",
      entityType: "live_vehicle",
      start: "2026-08-15T08:30:00-05:00",
      end: "2026-08-15T09:30:00-05:00",
    });
    const simulation = actionSimulationForOperation(
      "harbor",
      [delivery],
      "delivery",
    )!;

    expect(
      projectedEntityState(
        simulation,
        "truck-18",
        Date.parse("2026-08-15T08:35:00-05:00") / 1_000,
      )?.properties,
    ).toMatchObject({ load_cases: 24, completed_stops: 0 });
    expect(
      projectedEntityState(
        simulation,
        "truck-18",
        Date.parse("2026-08-15T09:30:00-05:00") / 1_000,
      )?.properties,
    ).toEqual({
      load_cases: 0,
      load_manifest: "Empty",
      completed_stops: 1,
    });
  });
});
