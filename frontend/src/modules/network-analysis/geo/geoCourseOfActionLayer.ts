import { COORDINATE_SYSTEM, type Layer } from "@deck.gl/core";
import { PathLayer } from "@deck.gl/layers";
import type { CourseOfAction } from "../courseOfAction";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";

export const GEO_COURSE_OF_ACTION_LAYER_ID = "network-geo-course-of-action";

export function createGeoCourseOfActionLayers(
  courses: readonly CourseOfAction[],
  modelMatrix?: readonly number[],
  stateColor?: readonly [number, number, number, number] | null,
): Layer[] {
  return courses
    .filter((course) => course.route.length >= 2)
    .map(
      (course) =>
        new PathLayer<CourseOfAction>({
          id: `${GEO_COURSE_OF_ACTION_LAYER_ID}-${course.operationId}`,
          data: [course],
          coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
          getPath: (item) => item.route,
          getColor: (item) =>
            stateColor && item.routeKind === "planned"
              ? [stateColor[0], stateColor[1], stateColor[2], stateColor[3]]
              : item.routeKind === "planned"
                ? [14, 165, 233, 235]
                : [245, 158, 11, 225],
          getWidth: course.routeKind === "planned" ? 4 : 3,
          widthUnits: "pixels",
          widthMinPixels: 2,
          capRounded: true,
          jointRounded: true,
          pickable: false,
          parameters: GEO_OVERLAY_PARAMETERS,
          modelMatrix: modelMatrix as never,
        }) as unknown as Layer,
    );
}
