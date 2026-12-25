import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { describe, expect, it } from "vitest";

import type { CourseOfAction } from "../courseOfAction";
import { createGeoCourseOfActionLayers } from "./geoCourseOfActionLayer";

function course(route: [number, number][]): CourseOfAction {
  return {
    operationId: "route-1",
    name: "Approved recovery route",
    objective: "Recover the shipment",
    durationMinutes: 1_187,
    dependencies: [],
    resources: [],
    feasibility: "feasible",
    expectedRisk: "low",
    confidence: 1,
    assumptions: [],
    route,
    stops: [],
    initialResourceState: {},
    routeKind: "planned",
    routeSource: "persisted",
    requiresApproval: false,
    simulationGroupId: "recovery",
    scheduledStartEpochSeconds: null,
    scheduledEndEpochSeconds: null,
  };
}

describe("geographic course-of-action routes", () => {
  it("renders every persisted road vertex as longitude and latitude", () => {
    const route = Array.from(
      { length: 11_826 },
      (_, index) => [-111.651382 + index / 100_000, 35.198323] as [number, number],
    );
    const [layer] = createGeoCourseOfActionLayers([course(route)]);
    const props = layer.props as unknown as {
      coordinateSystem: number;
      data: CourseOfAction[];
      getPath: (value: CourseOfAction) => [number, number][];
    };

    expect(props.coordinateSystem).toBe(COORDINATE_SYSTEM.LNGLAT);
    expect(props.getPath(props.data[0])).toBe(route);
    expect(props.getPath(props.data[0])).toHaveLength(11_826);
  });

  it("uses the selected object's declared operational-state color", () => {
    const cleared = [22, 133, 91, 255] as const;
    const [layer] = createGeoCourseOfActionLayers(
      [course([[-111.65, 35.19], [-97.74, 30.27]])],
      undefined,
      cleared,
    );
    const props = layer.props as unknown as {
      data: CourseOfAction[];
      getColor: (value: CourseOfAction) => number[];
    };

    expect(props.getColor(props.data[0])).toEqual(cleared);
  });

  it("keeps an alternative route distinct from the selected route state", () => {
    const alternative = {
      ...course([[-111.65, 35.19], [-97.74, 30.27]]),
      operationId: "route-alternative",
      routeKind: "alternative" as const,
    };
    const [, layer] = createGeoCourseOfActionLayers(
      [course([[-111.65, 35.19], [-97.74, 30.27]]), alternative],
      undefined,
      [22, 133, 91, 255],
    );
    const props = layer.props as unknown as {
      data: CourseOfAction[];
      getColor: (value: CourseOfAction) => number[];
    };

    expect(props.getColor(props.data[0])).toEqual([245, 158, 11, 225]);
  });
});
