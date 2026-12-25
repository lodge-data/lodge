import * as THREE from "three";

import type { EntityDetail } from "../entity-types";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import { isBatchedSourceMesh } from "./spatialMeshBatching";
import { disposeObject } from "./spatialThreeScene";

export type SpatialRelationship = EntityDetail["relationships"][number];

export interface SpatialDependencyLink {
  relationshipId: string | null;
  relationshipType: string;
  direction: string;
  entityId: string;
  entityName: string;
  from: [number, number, number];
  to: [number, number, number];
}

/** Keep the spatial dependency view honest: it only draws governed edges whose
 * other endpoint is also present in this immutable model revision. */
export function spatialDependencyLinks(
  selectedEntityId: string | null,
  placements: readonly SpatialEntityPlacement[],
  relationships: readonly SpatialRelationship[],
): SpatialDependencyLink[] {
  if (!selectedEntityId) return [];
  const byEntity = new Map(
    placements.map((placement) => [placement.entity_id, placement]),
  );
  const selected = byEntity.get(selectedEntityId);
  if (!selected) return [];
  const seen = new Set<string>();
  return relationships.flatMap((relationship) => {
    const related = byEntity.get(relationship.entity_id);
    const key =
      relationship.id ??
      `${relationship.relationship_type}:${relationship.entity_id}`;
    if (!related || seen.has(key)) return [];
    seen.add(key);
    return [
      {
        relationshipId: relationship.id ?? null,
        relationshipType: relationship.relationship_type,
        direction: relationship.direction,
        entityId: relationship.entity_id,
        entityName: relationship.entity_name,
        from: selected.position,
        to: related.position,
      },
    ];
  });
}

export function createSpatialDependencyGroup(
  links: readonly SpatialDependencyLink[],
): THREE.Group {
  const group = new THREE.Group();
  group.name = "governed-spatial-dependencies";
  group.userData.spatialDependencyOverlay = true;
  links.forEach((link) => {
    const from = new THREE.Vector3(...link.from);
    const to = new THREE.Vector3(...link.to);
    const lift =
      Math.max(from.z, to.z) + Math.max(from.distanceTo(to) * 0.12, 0.06);
    const geometry = new THREE.BufferGeometry().setFromPoints([
      from,
      new THREE.Vector3(from.x, from.y, lift),
      new THREE.Vector3(to.x, to.y, lift),
      to,
    ]);
    const line = new THREE.Line(
      geometry,
      new THREE.LineDashedMaterial({
        color: "#67e8f9",
        dashSize: 0.045,
        gapSize: 0.025,
        transparent: true,
        opacity: 0.92,
        depthTest: false,
      }),
    );
    line.computeLineDistances();
    line.renderOrder = 20;
    line.userData = {
      relationshipId: link.relationshipId,
      relationshipType: link.relationshipType,
      relatedEntityId: link.entityId,
    };
    group.add(line);
  });
  return group;
}

export function replaceSpatialDependencyGroup(
  world: THREE.Group | null,
  links: readonly SpatialDependencyLink[],
) {
  if (!world) return;
  world.children
    .filter((child) => child.userData.spatialDependencyOverlay)
    .forEach((child) => {
      world.remove(child);
      disposeObject(child);
    });
  if (links.length) world.add(createSpatialDependencyGroup(links));
}

/** Emphasize the selected dependency neighborhood while preserving every
 * material's authored opacity so clearing selection is lossless. */
export function applySpatialDependencyEmphasis(
  entityObjects: ReadonlyMap<string, THREE.Object3D>,
  selectedEntityId: string | null,
  relatedEntityIds: ReadonlySet<string>,
) {
  const effectiveSelectedEntityId =
    selectedEntityId && entityObjects.has(selectedEntityId)
      ? selectedEntityId
      : null;
  entityObjects.forEach((object, entityId) => {
    const inNeighborhood =
      !effectiveSelectedEntityId ||
      entityId === effectiveSelectedEntityId ||
      relatedEntityIds.has(entityId);
    object.traverse((child) => {
      // A batched source mesh is hidden behind its merged stand-in and never
      // reaches a render list, so emphasizing it is pure work: one governed CAD
      // assembly holds 35,000 of them.
      if (!(child instanceof THREE.Mesh) || isBatchedSourceMesh(child)) return;
      const materials = Array.isArray(child.material)
        ? child.material
        : [child.material];
      materials.forEach((material) => {
        if (material.userData.spatialBaseOpacity === undefined) {
          material.userData.spatialBaseOpacity = material.opacity;
          material.userData.spatialBaseTransparent = material.transparent;
          material.userData.spatialBaseDepthWrite = material.depthWrite;
        }
        const baseOpacity = Number(material.userData.spatialBaseOpacity);
        material.opacity = inNeighborhood ? baseOpacity : baseOpacity * 0.16;
        material.transparent =
          Boolean(material.userData.spatialBaseTransparent) || !inNeighborhood;
        material.depthWrite =
          Boolean(material.userData.spatialBaseDepthWrite) && inNeighborhood;
        if (material instanceof THREE.MeshStandardMaterial) {
          material.emissive.set(
            entityId === effectiveSelectedEntityId ? "#facc15" : "#000000",
          );
          material.emissiveIntensity =
            entityId === effectiveSelectedEntityId ? 0.32 : 0;
        }
        material.needsUpdate = true;
      });
    });
  });
}

export function applySpatialDependencyScene(
  entityObjects: ReadonlyMap<string, THREE.Object3D>,
  world: THREE.Group | null,
  selectedEntityId: string | null,
  links: readonly SpatialDependencyLink[],
) {
  applySpatialDependencyEmphasis(
    entityObjects,
    selectedEntityId,
    new Set(links.map((link) => link.entityId)),
  );
  replaceSpatialDependencyGroup(world, links);
}
