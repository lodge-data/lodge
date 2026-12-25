import { describe, expect, it } from "vitest";

import type { EntityDetail } from "../types";
import { routePlanFromEntityDetail } from "./useGeoSelectedRoutePlan";

function detail(properties: Record<string, unknown>): EntityDetail {
  return { properties } as EntityDetail;
}

describe("routePlanFromEntityDetail", () => {
  it("uses the current operational route ahead of the source plan", () => {
    const routePlan = {
      plan_id: "recovery",
      geometry: {
        coordinates: [
          [1, 2],
          [3, 4],
        ],
      },
    };
    expect(
      routePlanFromEntityDetail(
        detail({
          route_plan: routePlan,
          planned_route: { plan_id: "baseline" },
        }),
      ),
    ).toBe(routePlan);
  });

  it("reads a moving object's approved planned route", () => {
    const plannedRoute = { plan_id: "recovery" };
    expect(
      routePlanFromEntityDetail(detail({ planned_route: plannedRoute })),
    ).toBe(plannedRoute);
  });
});
