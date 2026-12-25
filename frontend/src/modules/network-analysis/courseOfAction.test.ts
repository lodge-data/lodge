import { describe, expect, it } from "vitest";
import { courseOfAction, persistedRouteCourses } from "./courseOfAction";

describe("courseOfAction", () => {
  it("parses governed operation comparison and route fields", () => {
    const parsed = courseOfAction({
      id: "op-1",
      name: "dispatch_team",
      display_name: "Dispatch team",
      description: null,
      allowed_source_states: [],
      resulting_state: null,
      parameter_schema: {},
      approval_policy: { requires_approval: true },
      adapter_config: {
        course_of_action: {
          objective: "Inspect the affected site",
          duration_minutes: 45,
          scheduled_start_at: "2026-08-15T10:30:00-05:00",
          scheduled_end_at: "2026-08-15T11:15:00-05:00",
          dependencies: ["Supervisor approval"],
          resources: [
            {
              id: "team-1",
              name: "Team Alpha",
              entity_type: "sales_rep",
              available: true,
            },
          ],
          feasibility: "feasible",
          expected_risk: "low",
          confidence: 0.88,
          assumptions: ["Road remains open"],
          route_kind: "planned",
          route: [[-87.63, 41.88], [-87.61, 41.89]],
        },
      },
    });

    expect(parsed).toMatchObject({
      objective: "Inspect the affected site",
      durationMinutes: 45,
      feasibility: "feasible",
      expectedRisk: "low",
      confidence: 0.88,
      requiresApproval: true,
      scheduledStartEpochSeconds:
        Date.parse("2026-08-15T10:30:00-05:00") / 1_000,
      scheduledEndEpochSeconds:
        Date.parse("2026-08-15T11:15:00-05:00") / 1_000,
    });
    expect(parsed?.resources[0]?.entityType).toBe("sales_rep");
    expect(parsed?.route).toHaveLength(2);
  });

  it("rejects operations without comparison metadata", () => {
    expect(
      courseOfAction({
        id: "op-2",
        name: "noop",
        display_name: "Noop",
        description: null,
        allowed_source_states: [],
        resulting_state: null,
        parameter_schema: {},
        approval_policy: {},
        adapter_config: {},
      }),
    ).toBeNull();
  });

  it("renders persisted road-planner geometry as an approved course", () => {
    expect(
      persistedRouteCourses({
        resource: { id: "truck-18", name: "Truck 18" },
        duration_seconds: 1800,
        geometry: { type: "LineString", coordinates: [[-87.9, 43], [-87.8, 43.1]] },
      })[0],
    ).toMatchObject({
      name: "Truck 18 planned route",
      durationMinutes: 30,
      route: [[-87.9, 43], [-87.8, 43.1]],
      routeKind: "planned",
    });
  });

  it("preserves full road-provider geometry without sampling", () => {
    const coordinates = Array.from({ length: 11_826 }, (_, index) => [
      -112 + index / 100_000,
      32 + index / 200_000,
    ]);

    const course = persistedRouteCourses({
      resource: { id: "shipment-1", name: "Shipment 1" },
      geometry: { type: "LineString", coordinates },
    })[0];

    expect(course?.route).toHaveLength(11_826);
    expect(course?.route[0]).toEqual(coordinates[0]);
    expect(course?.route.at(-1)).toEqual(coordinates.at(-1));
  });

  it("parses every resource route in a persisted route plan", () => {
    const courses = persistedRouteCourses({
      routes: [
        { resource: { id: "truck-18", name: "Truck 18" }, route_kind: "planned", geometry: { coordinates: [[-88, 43], [-87.9, 43.1]] } },
        { resource: { id: "truck-24", name: "Truck 24" }, route_kind: "alternative", geometry: { coordinates: [[-89, 44], [-88.8, 44.2]] } },
      ],
    });

    expect(courses.map((course) => course.resources[0]?.name)).toEqual([
      "Truck 18",
      "Truck 24",
    ]);
    expect(courses.map((course) => course.routeKind)).toEqual([
      "planned",
      "alternative",
    ]);
  });
});
