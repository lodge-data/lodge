import { GEO_LABEL_LAYER_ID, GEO_NODE_LAYER_ID } from "./geoNodeLayers";
import { GEO_TRACK_FIXES_LAYER_ID, type GeoTrackFix } from "./geoTracks";
import { DRAWING_LAYER_PREFIX } from "./drawing/layers";
import type { DrawnPolygon } from "./drawing/types";
import type { GeoAnnotation } from "./annotations/types";
import type { GeoPointerInfo } from "./drawing/types";
import type { GeoScene } from "./geoScene";

interface EntityObject {
  id?: unknown;
  entityId?: unknown;
  entity_id?: unknown;
}

export type GeoContextTarget =
  | { kind: "entity"; entityId: string }
  | { kind: "track-fix"; fix: GeoTrackFix }
  | { kind: "region"; region: DrawnPolygon }
  | { kind: "annotation"; annotation: GeoAnnotation };

function annotationTarget(layerId: string, object: unknown): GeoContextTarget | null {
  if (!layerId.startsWith("geo-annotations-") || !object) return null;
  const annotation = object as Partial<GeoAnnotation>;
  if (typeof annotation.id !== "string" || annotation.id === "draft") return null;
  if (typeof annotation.label !== "string" || !annotation.geometry) return null;
  return { kind: "annotation", annotation: annotation as GeoAnnotation };
}

/** Resolve the concrete map object under a context gesture. */
export function geoContextTarget(
  info: GeoPointerInfo | null | undefined,
  scene: GeoScene | null,
): GeoContextTarget | null {
  if (!info) return null;
  const layerId = info.layer?.id ?? "";
  if (layerId === GEO_TRACK_FIXES_LAYER_ID && info.object) {
    return { kind: "track-fix", fix: info.object as GeoTrackFix };
  }
  if (layerId.startsWith(DRAWING_LAYER_PREFIX) && info.object) {
    const region = info.object as Partial<DrawnPolygon>;
    if (typeof region.id === "string" && typeof region.name === "string" && region.geometry) {
      return { kind: "region", region: region as DrawnPolygon };
    }
  }
  const annotation = annotationTarget(layerId, info.object);
  if (annotation) return annotation;
  const entityId = geoContextEntityId(info, scene);
  return entityId ? { kind: "entity", entityId } : null;
}

/** Resolve only ontology-backed marks; annotations and regions own their editors. */
export function geoContextEntityId(
  info: GeoPointerInfo | null | undefined,
  scene: GeoScene | null,
): string | null {
  if (!info) return null;
  const object = info.object as EntityObject | null | undefined;
  if (typeof object?.entityId === "string") return object.entityId;
  if (typeof object?.entity_id === "string") return object.entity_id;
  if (info.layer?.id === GEO_LABEL_LAYER_ID && typeof object?.id === "string") {
    return object.id;
  }
  const layerId = info.layer?.id ?? "";
  const isSceneNode = layerId.startsWith(GEO_NODE_LAYER_ID);
  const isSceneIcon = layerId.startsWith("network-geo-icon-");
  if ((!isSceneNode && !isSceneIcon) || !scene || info.index == null || info.index < 0) {
    return null;
  }
  if (isSceneIcon) {
    const sceneIndices = (info.layer?.props?.data as {
      sceneIndices?: Int32Array;
    } | undefined)?.sceneIndices;
    const sceneIndex = sceneIndices?.[info.index];
    return sceneIndex == null ? null : scene.getNodeId(sceneIndex);
  }
  return scene.getNodeId(info.index);
}
