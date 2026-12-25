import { describe, expect, it, vi } from "vitest";

import { GEO_OVERLAY_PARAMETERS } from "../geoDepth";
import {
  ANNOTATION_HANDLE_LAYER_ID,
  ANNOTATION_PATH_LAYER_ID,
  createGeoAnnotationLayers,
} from "./layers";
import { annotationFromPick, moveAnnotationVertex } from "./useGeoAnnotations";

describe("createGeoAnnotationLayers", () => {
  it("keeps every annotation layer visible above terrain", () => {
    const layers = createGeoAnnotationLayers(
      [
        {
          id: "note-1",
          kind: "point",
          label: "Gate",
          geometry: { type: "Point", coordinates: [-105, 39] },
          created_at: "2026-08-12T12:00:00Z",
        },
      ],
      [],
      vi.fn(),
    );
    expect(layers).not.toHaveLength(0);
    expect(layers.every((layer) => layer.props.parameters === GEO_OVERLAY_PARAMETERS))
      .toBe(true);
  });

  it("uses the annotation tone and strengthens the selected mark", () => {
    const annotation = {
      id: "note-1",
      kind: "point" as const,
      label: "Gate",
      tone: "red" as const,
      geometry: { type: "Point" as const, coordinates: [-105, 39] as [number, number] },
      created_at: "2026-08-12T12:00:00Z",
    };
    const layers = createGeoAnnotationLayers(
      [annotation],
      [],
      vi.fn(),
      annotation.id,
    );
    const point = layers.find((layer) => layer.id.includes("points"));
    const pointProps = point?.props as unknown as {
      getLineColor: (item: typeof annotation) => number[];
      getLineWidth: (item: typeof annotation) => number;
    };

    expect(pointProps.getLineColor(annotation)).toEqual([248, 113, 113, 255]);
    expect(pointProps.getLineWidth(annotation)).toBe(5);
  });

  it("exposes draggable handles for a selected line", () => {
    const annotation = {
      id: "route-1",
      kind: "line" as const,
      label: "Route",
      geometry: {
        type: "LineString" as const,
        coordinates: [[-87.7, 41.9], [-87.6, 41.8]] as [number, number][],
      },
      created_at: "2026-08-12T12:00:00Z",
    };
    const layers = createGeoAnnotationLayers([annotation], [], vi.fn(), annotation.id);
    const handles = layers.find((layer) => layer.id === ANNOTATION_HANDLE_LAYER_ID);
    expect(handles?.props.data).toHaveLength(2);
  });

  it("moves only the addressed endpoint", () => {
    const annotation = {
      id: "route-1",
      kind: "line" as const,
      label: "Route",
      geometry: {
        type: "LineString" as const,
        coordinates: [[-87.7, 41.9], [-87.6, 41.8]] as [number, number][],
      },
      created_at: "2026-08-12T12:00:00Z",
    };
    const moved = moveAnnotationVertex(annotation, 1, [-87.5, 41.7]);
    expect(moved.geometry).toEqual({
      type: "LineString",
      coordinates: [[-87.7, 41.9], [-87.5, 41.7]],
    });
    expect(annotation.geometry.coordinates[1]).toEqual([-87.6, 41.8]);
  });

  it("routes an existing line to selection while the map is in pan mode", () => {
    const annotation = {
      id: "route-1",
      kind: "line" as const,
      label: "Route",
      geometry: {
        type: "LineString" as const,
        coordinates: [[-87.7, 41.9], [-87.6, 41.8]] as [number, number][],
      },
      created_at: "2026-08-12T12:00:00Z",
    };
    expect(annotationFromPick({ object: annotation, layer: { id: ANNOTATION_PATH_LAYER_ID } }))
      .toBe(annotation);
  });
});
