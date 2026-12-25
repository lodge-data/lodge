import type { Layer } from "@deck.gl/core";
import { PathLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import type { GeoAnnotation, GeoAnnotationTone } from "./types";
import { GEO_OVERLAY_PARAMETERS } from "../geoDepth";

export const ANNOTATION_HANDLE_LAYER_ID = "geo-annotation-handles";
export const ANNOTATION_PATH_LAYER_ID = "geo-annotations-paths";
export const ANNOTATION_POINT_LAYER_ID = "geo-annotations-points";
export const ANNOTATION_LABEL_LAYER_ID = "geo-annotations-labels";

export interface AnnotationVertexRef {
  annotationId: string;
  index: number;
  position: [number, number];
}

const INK: [number, number, number, number] = [255, 177, 32, 255];
const BACKGROUND: [number, number, number, number] = [18, 20, 28, 235];
const TONES: Record<GeoAnnotationTone, [number, number, number, number]> = {
  amber: INK,
  blue: [56, 189, 248, 255],
  red: [248, 113, 113, 255],
  green: [52, 211, 153, 255],
};

function ink(annotation: GeoAnnotation): [number, number, number, number] {
  return TONES[annotation.tone ?? "amber"] ?? INK;
}

function path(annotation: GeoAnnotation): [number, number][] {
  if (annotation.geometry.type === "LineString") return annotation.geometry.coordinates;
  if (annotation.geometry.type === "Polygon") return annotation.geometry.coordinates[0] ?? [];
  return [];
}

function anchor(annotation: GeoAnnotation): [number, number] {
  if (annotation.geometry.type === "Point") return annotation.geometry.coordinates;
  const points = path(annotation);
  if (!points.length) return [0, 0];
  const total = points.reduce(
    (sum, point) => [sum[0] + point[0], sum[1] + point[1]],
    [0, 0],
  );
  return [total[0] / points.length, total[1] / points.length];
}

export function createGeoAnnotationLayers(
  annotations: GeoAnnotation[],
  draft: [number, number][],
  onSelect: (annotation: GeoAnnotation) => void,
  selectedId: string | null = null,
): Layer[] {
  const paths = annotations.filter((annotation) => annotation.geometry.type !== "Point");
  const points = annotations.filter((annotation) => annotation.geometry.type === "Point");
  const layers: Layer[] = [];
  if (paths.length || draft.length > 1) {
    layers.push(
      new PathLayer<GeoAnnotation | { id: string; geometry: { type: "LineString"; coordinates: [number, number][] } }>({
        id: ANNOTATION_PATH_LAYER_ID,
        data: [
          ...paths,
          ...(draft.length > 1
            ? [{ id: "draft", geometry: { type: "LineString" as const, coordinates: draft } }]
            : []),
        ],
        getPath: (item) => path(item as GeoAnnotation),
        getColor: (item) => item.id === "draft" ? INK : ink(item as GeoAnnotation),
        getWidth: (item) => item.id === selectedId ? 5 : 3,
        widthUnits: "pixels",
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
        onClick: ({ object }) => {
          if (object && object.id !== "draft") onSelect(object as GeoAnnotation);
        },
      }) as unknown as Layer,
    );
  }
  if (points.length) {
    layers.push(
      new ScatterplotLayer<GeoAnnotation>({
        id: ANNOTATION_POINT_LAYER_ID,
        data: points,
        getPosition: anchor,
        getRadius: 9,
        radiusUnits: "pixels",
        getFillColor: BACKGROUND,
        getLineColor: ink,
        lineWidthUnits: "pixels",
        getLineWidth: (annotation) => annotation.id === selectedId ? 5 : 3,
        stroked: true,
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
        onClick: ({ object }) => object && onSelect(object),
      }) as unknown as Layer,
    );
  }
  const selected = annotations.find((annotation) => annotation.id === selectedId);
  const selectedPath = selected
    ? selected.geometry.type === "Point"
      ? [selected.geometry.coordinates]
      : path(selected)
    : [];
  if (selected && selectedPath.length) {
    const vertices = selectedPath.map((position, index) => ({
      annotationId: selected.id,
      index,
      position,
    }));
    layers.push(
      new ScatterplotLayer<AnnotationVertexRef>({
        id: ANNOTATION_HANDLE_LAYER_ID,
        data: vertices,
        getPosition: (vertex) => vertex.position,
        getRadius: 6,
        radiusUnits: "pixels",
        getFillColor: BACKGROUND,
        getLineColor: ink(selected),
        getLineWidth: 2,
        lineWidthUnits: "pixels",
        stroked: true,
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
      }) as unknown as Layer,
    );
  }
  if (annotations.length) {
    layers.push(
      new TextLayer<GeoAnnotation>({
        id: ANNOTATION_LABEL_LAYER_ID,
        data: annotations,
        getPosition: anchor,
        getText: (annotation) => annotation.label,
        getSize: 12,
        sizeUnits: "pixels",
        getColor: ink,
        getBackgroundColor: BACKGROUND,
        background: true,
        backgroundPadding: [5, 3],
        getPixelOffset: [0, -18],
        fontFamily: "ui-monospace, SFMono-Regular, monospace",
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
        onClick: ({ object }) => object && onSelect(object),
      }) as unknown as Layer,
    );
  }
  return layers;
}
