import * as THREE from "three";
import { describe, expect, it } from "vitest";

import type { SpatialEntityPlacement } from "./spatialPlacements";
import {
  applySpatialDependencyEmphasis,
  createSpatialDependencyGroup,
  spatialDependencyLinks,
  type SpatialRelationship,
} from "./spatialDependencies";

function placement(entityId: string, x: number): SpatialEntityPlacement {
  return {
    id: `placement-${entityId}`,
    entity_id: entityId,
    canonical_name: entityId,
    entity_type: "component",
    position: [x, 0, 0.5],
    orientation_degrees: [0, 0, 0],
    geometry: { kind: "box", dimensions_m: [1, 1, 1] },
    render_mode: "reconstruction_only",
    frame_path_entity_ids: [entityId, "assembly"],
    observed_at: null,
    confidence: 1,
    color: null,
    icon: null,
  };
}

function relationship(
  entityId: string,
  relationshipType: string,
): SpatialRelationship {
  return {
    id: `relationship-${entityId}`,
    direction: "outgoing",
    relationship_type: relationshipType,
    entity_id: entityId,
    entity_name: entityId,
    entity_type: "component",
  };
}

describe("spatialDependencyLinks", () => {
  it("only projects governed relationships whose endpoints are in the model", () => {
    const links = spatialDependencyLinks(
      "battery",
      [placement("battery", 0), placement("motor", 1)],
      [
        relationship("motor", "powers"),
        relationship("requirement", "satisfies"),
      ],
    );

    expect(links).toEqual([
      expect.objectContaining({
        entityId: "motor",
        relationshipType: "powers",
        from: [0, 0, 0.5],
        to: [1, 0, 0.5],
      }),
    ]);
  });

  it("draws auditable dashed links without adding pickable fake entities", () => {
    const group = createSpatialDependencyGroup([
      {
        relationshipId: "r1",
        relationshipType: "powers",
        direction: "outgoing",
        entityId: "motor",
        entityName: "Motor",
        from: [0, 0, 0.5],
        to: [1, 0, 0.5],
      },
    ]);

    expect(group.name).toBe("governed-spatial-dependencies");
    expect(group.children).toHaveLength(1);
    expect(group.children[0]?.userData).toMatchObject({
      relationshipId: "r1",
      relationshipType: "powers",
      relatedEntityId: "motor",
    });
  });
});

describe("applySpatialDependencyEmphasis", () => {
  it("dims unrelated parts and restores authored material state when cleared", () => {
    const selected = new THREE.Mesh(
      new THREE.BoxGeometry(),
      new THREE.MeshStandardMaterial({ opacity: 1 }),
    );
    const unrelated = new THREE.Mesh(
      new THREE.BoxGeometry(),
      new THREE.MeshStandardMaterial({ opacity: 0.8 }),
    );
    const objects = new Map<string, THREE.Object3D>([
      ["battery", selected],
      ["camera", unrelated],
    ]);

    applySpatialDependencyEmphasis(objects, "battery", new Set());
    expect((unrelated.material as THREE.Material).opacity).toBeCloseTo(0.128);
    expect((unrelated.material as THREE.Material).transparent).toBe(true);

    applySpatialDependencyEmphasis(objects, null, new Set());
    expect((unrelated.material as THREE.Material).opacity).toBe(0.8);
    expect((unrelated.material as THREE.Material).transparent).toBe(false);
  });

  it("leaves batched source geometry alone, since it never reaches a render list", () => {
    // Batching hides 35,000 source meshes behind one merged stand-in; they are
    // off every render list, so dimming them produces no pixels.
    const drawn = new THREE.Mesh(
      new THREE.BoxGeometry(),
      new THREE.MeshStandardMaterial({ opacity: 1 }),
    );
    const batchedSource = new THREE.Mesh(
      new THREE.BoxGeometry(),
      new THREE.MeshStandardMaterial({ opacity: 1 }),
    );
    batchedSource.userData.lodgeBatchedSource = true;
    const facility = new THREE.Group();
    facility.add(drawn, batchedSource);
    const objects = new Map<string, THREE.Object3D>([
      ["facility", facility],
      [
        "battery",
        new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshStandardMaterial()),
      ],
    ]);

    applySpatialDependencyEmphasis(objects, "battery", new Set());

    expect((drawn.material as THREE.Material).opacity).toBeCloseTo(0.16);
    expect((batchedSource.material as THREE.Material).opacity).toBe(1);
  });
});
