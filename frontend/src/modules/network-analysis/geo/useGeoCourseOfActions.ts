import { useEffect, useMemo, useState } from "react";
import type { Layer } from "@deck.gl/core";

import { getEntityOperations } from "@/modules/operations/entityAttentionApi";
import {
  coursesOfAction,
  persistedRouteCourses,
  type CourseOfAction,
} from "../courseOfAction";
import { createGeoCourseOfActionLayers } from "./geoCourseOfActionLayer";
import {
  buildGeoSimulationScene,
  type GeoActionSimulation,
} from "./geoActionSimulation";
import type { ObjectStateColors } from "./geoObjectStateColors";
import type { GeoTrackScene } from "./geoTracks";
import type {
  GeoObjectState,
  GeoObjectStateLegendRow,
} from "./useGeoObjectStates";

export interface GeoRouteStatePresentation {
  color: readonly [number, number, number, number];
  label: string;
}

export function geoRouteStatePresentation(
  entityId: string | null,
  states: Readonly<Record<string, GeoObjectState>>,
  legend: readonly GeoObjectStateLegendRow[],
  colors?: ObjectStateColors,
): GeoRouteStatePresentation | null {
  const state = entityId ? states[entityId] : undefined;
  const color = state && colors
    ? colors.colorFor(state.entity_type, state.state)
    : null;
  if (!state || !color) return null;
  const row = legend.find(
    (candidate) =>
      candidate.entity_type === state.entity_type &&
      candidate.state === state.state,
  );
  return { color, label: row?.display_name ?? state.state };
}

export function useGeoCourseOfActions(
  entityId: string | null,
  plannedRoute: unknown,
  modelMatrix?: readonly number[],
  simulation: GeoActionSimulation | null = null,
  stateColor?: readonly [number, number, number, number] | null,
): {
  courses: CourseOfAction[];
  layers: Layer[];
  projectedScene: GeoTrackScene | null;
} {
  const [answer, setAnswer] = useState<{
    key: string;
    courses: CourseOfAction[];
  } | null>(null);

  useEffect(() => {
    if (!entityId) return;
    const controller = new AbortController();
    void getEntityOperations(entityId, controller.signal)
      .then((operations) => {
        if (!controller.signal.aborted)
          setAnswer({ key: entityId, courses: coursesOfAction(operations) });
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setAnswer({ key: entityId, courses: [] });
      });
    return () => controller.abort();
  }, [entityId]);

  const courses = useMemo(() => {
    if (simulation) return simulation.courses;
    const operationCourses = answer?.key === entityId ? answer.courses : [];
    return [...persistedRouteCourses(plannedRoute), ...operationCourses];
  }, [answer, entityId, plannedRoute, simulation]);
  const layers = useMemo(
    () => createGeoCourseOfActionLayers(courses, modelMatrix, stateColor),
    [courses, modelMatrix, stateColor],
  );
  const projectedScene = useMemo(
    () => buildGeoSimulationScene(courses, simulation),
    [courses, simulation],
  );
  return { courses, layers, projectedScene };
}
