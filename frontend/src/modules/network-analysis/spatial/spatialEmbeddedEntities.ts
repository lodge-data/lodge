import * as THREE from "three";
import { defineSourceText } from "@/lib/i18n";
import type { SpatialVisualNodeBinding } from "./spatialPlacements";

const EMBEDDED_ENTITY_ID_KEY = "lodgeEntityId";

export function applyVisualNodeBindings(
  root: THREE.Object3D,
  bindings: readonly SpatialVisualNodeBinding[],
): void {
  const objectsByPath = new Map<string, THREE.Object3D>();
  const visit = (object: THREE.Object3D, path: string[]) => {
    if (path.length) objectsByPath.set(JSON.stringify(path), object);
    object.children.forEach((child) => visit(child, [...path, child.name]));
  };
  root.children.forEach((child) => visit(child, [child.name]));
  bindings.forEach((binding) => {
    const object = objectsByPath.get(JSON.stringify(binding.node_path));
    if (!object) {
      throw new Error(
        defineSourceText("Governed visual node path is unavailable: {path}", {
          path: binding.node_path.join("/"),
        }),
      );
    }
    object.userData[EMBEDDED_ENTITY_ID_KEY] = binding.entity_id;
  });
}

/**
 * True when this node carries a governed identity of its own instead of
 * inheriting one, whether from a visual-node binding or from the asset's own
 * glTF extras.
 */
export function hasEmbeddedEntityId(object: THREE.Object3D): boolean {
  const embedded = object.userData[EMBEDDED_ENTITY_ID_KEY];
  return typeof embedded === "string" && embedded.trim().length > 0;
}

export function prepareSpatialEntityIdentity(
  root: THREE.Object3D,
  fallbackEntityId: string,
): void {
  root.traverse((object) => {
    const embedded = object.userData[EMBEDDED_ENTITY_ID_KEY];
    const inherited = object.parent?.userData.entityId;
    object.userData.entityId =
      typeof embedded === "string" && embedded.trim()
        ? embedded
        : typeof inherited === "string" && inherited
          ? inherited
          : fallbackEntityId;
  });
}

export function registerEmbeddedSpatialEntities(
  objects: Map<string, THREE.Object3D>,
  facility: THREE.Object3D,
  facilityEntityId: string,
): void {
  objects.set(facilityEntityId, facility);
  facility.traverse((object) => {
    const embedded = object.userData[EMBEDDED_ENTITY_ID_KEY];
    if (typeof embedded !== "string" || !embedded.trim()) return;
    if (object.parent?.userData.entityId === embedded) return;
    object.userData.lodgeEmbeddedEntity = true;
    objects.set(embedded, object);
  });
}

export function isEmbeddedSpatialEntity(object: THREE.Object3D): boolean {
  return object.userData.lodgeEmbeddedEntity === true;
}
