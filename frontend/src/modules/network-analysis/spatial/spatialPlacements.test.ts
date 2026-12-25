import { describe, expect, it, vi } from "vitest";
import type { SimpleMeshLayer } from "@deck.gl/mesh-layers";

import {
  createSpatialPlacementLayers,
  isSpatialPlacementVisible,
  spatialObjectSetKey,
  type SpatialEntityPlacement,
} from "./spatialPlacements";

const placement: SpatialEntityPlacement = {
  id: "placement-1",
  entity_id: "entity-1",
  canonical_name: "Coffee table",
  entity_type: "furniture",
  position: [0.2, -0.15, 0.58],
  orientation_degrees: [0, 0, 0],
  geometry: {
    kind: "box",
    dimensions_m: [1.15, 0.7, 0.42],
  },
  render_mode: "overlay_and_reconstruction",
  frame_path_entity_ids: ["entity-1", "room-1"],
  observed_at: null,
  confidence: 1,
  assurance: {
    status: "accepted",
    geometry_fidelity: "source_geometry",
    geometry_review_status: "accepted",
    placement_review_status: "accepted",
    placement_evidence: "source_located",
  },
  color: "#22c55e",
  icon: "box",
};

describe("createSpatialPlacementLayers", () => {
  it("makes ontology entities clickable and highlights the selection", () => {
    const onSelect = vi.fn();
    const layers = createSpatialPlacementLayers(
      [placement],
      "entity-1",
      onSelect,
    );
    const geometryLayer = layers[0] as SimpleMeshLayer<SpatialEntityPlacement>;

    expect(layers).toHaveLength(2);
    expect(geometryLayer.props.data).toEqual([placement]);
    expect(geometryLayer.props.id).toBe("spatial-entity-geometry");
    expect(geometryLayer.props.pickable).toBe(true);
    const getScale = geometryLayer.props.getScale as (
      value: SpatialEntityPlacement,
    ) => [number, number, number];
    const getColor = geometryLayer.props.getColor as (
      value: SpatialEntityPlacement,
    ) => [number, number, number, number];
    expect(getScale(placement)).toEqual([0.575, 0.35, 0.21]);
    expect(getColor(placement)).toEqual([250, 204, 21, 255]);
    const onClick = geometryLayer.props.onClick;
    expect(onClick).toBeTypeOf("function");
    expect(onClick?.({ object: placement } as never, {} as never)).toBe(true);
    expect(onSelect).toHaveBeenCalledWith("entity-1");
  });

  it("renders a loaded GLB as the entity geometry rather than a box", () => {
    const glbPlacement: SpatialEntityPlacement = {
      ...placement,
      entity_id: "sofa-1",
      geometry: {
        kind: "glb",
        url: "/geometry/sofa.glb",
        visual_node_bindings: [],
        source_file_id: "file-1",
      },
    };
    const layers = createSpatialPlacementLayers(
      [glbPlacement],
      null,
      undefined,
      new Map([["/geometry/sofa.glb", { scene: "sofa" }]]),
    );

    expect(layers[0].props.data).toEqual([]);
    expect(layers[1].props.id).toBe("spatial-entity-scene-sofa-1");
    expect(layers[1].props.data).toEqual([glbPlacement]);
    expect(layers[1].props.pickable).toBe(true);
    expect(layers[1].props.getColor).toEqual([34, 197, 94, 235]);
  });
});

describe("spatialObjectSetKey", () => {
  it("changes when late placement membership arrives", () => {
    expect(spatialObjectSetKey([])).toBe("");
    expect(spatialObjectSetKey([placement])).toBe("current:entity-1:box");
  });

  it("does not rebuild scene objects for pose-only edits", () => {
    const moved = {
      ...placement,
      position: [9, 8, 7],
    } satisfies SpatialEntityPlacement;
    expect(spatialObjectSetKey([moved])).toBe(spatialObjectSetKey([placement]));
  });

  it("tracks baseline ghosts independently from current objects", () => {
    expect(spatialObjectSetKey([], [placement])).toBe("baseline:entity-1:box");
  });
});

describe("isSpatialPlacementVisible", () => {
  it("keeps source-covered decomposition geometry out of overlays", () => {
    const decomposition = {
      ...placement,
      render_mode: "reconstruction_only" as const,
    };

    expect(isSpatialPlacementVisible("scan", decomposition)).toBe(false);
    expect(isSpatialPlacementVisible("overlay", decomposition)).toBe(false);
    expect(isSpatialPlacementVisible("reconstruction", decomposition)).toBe(
      true,
    );
    expect(isSpatialPlacementVisible("overlay", placement)).toBe(true);
  });
});

describe("placement assurance", () => {
  it("keeps accepted source geometry solid when only its fine-grained locator is absent", async () => {
    const { isSpatialPlacementProvisional, spatialPlacementAssuranceLabel } =
      await import("./spatialPlacements");
    const acceptedUnlocated = {
      ...placement,
      assurance: {
        ...placement.assurance!,
        status: "accepted_unlocated" as const,
        placement_evidence: "projection_only" as const,
      },
    };

    expect(isSpatialPlacementProvisional(acceptedUnlocated)).toBe(false);
    expect(spatialPlacementAssuranceLabel(acceptedUnlocated)).toBe(
      "Accepted placement · source detail missing",
    );
  });

  it("does not call an accepted unlocated envelope a verified placement", async () => {
    const { spatialPlacementAssuranceLabel } =
      await import("./spatialPlacements");
    const envelope = {
      ...placement,
      geometry: {
        kind: "box" as const,
        dimensions_m: [0.2, 0.1, 0.1] as [number, number, number],
      },
      assurance: {
        ...placement.assurance!,
        status: "accepted_unlocated" as const,
        geometry_fidelity: "parametric_envelope" as const,
        placement_evidence: "projection_only" as const,
      },
    };

    expect(spatialPlacementAssuranceLabel(envelope)).toBe(
      "Unverified envelope placement",
    );
  });

  it("fails visually closed when assurance is absent", async () => {
    const { isSpatialPlacementProvisional, spatialPlacementContextRows } =
      await import("./spatialPlacements");
    const unknown = { ...placement, assurance: undefined };

    expect(isSpatialPlacementProvisional(unknown)).toBe(true);
    expect(spatialPlacementContextRows(unknown)).toEqual([
      "Placement assurance unavailable",
      "Geometry · simplified envelope, not detailed CAD",
      "Placement uncertainty · not quantified",
      "Concept review only · not verification or qualification evidence",
    ]);
  });

  it("explains a proposed envelope without qualification jargon", async () => {
    const { isSpatialPlacementProvisional, spatialPlacementContextRows } =
      await import("./spatialPlacements");
    const proposed = {
      ...placement,
      assurance: {
        status: "proposed" as const,
        geometry_fidelity: "parametric_envelope" as const,
        geometry_review_status: "accepted",
        placement_review_status: "proposed",
        placement_evidence: "projection_only" as const,
      },
    };

    expect(isSpatialPlacementProvisional(proposed)).toBe(true);
    expect(spatialPlacementContextRows(proposed)).toEqual([
      "Proposed placement",
      "Geometry · simplified envelope, not detailed CAD",
      "Placement uncertainty · not quantified",
      "Concept review only · not verification or qualification evidence",
    ]);
  });

  it("shows the governing review rationale in the selected-object summary", async () => {
    const { spatialPlacementContextRows } = await import("./spatialPlacements");
    const reviewed = {
      ...placement,
      placement_review: {
        id: "review-1",
        decision: "request_revision" as const,
        effective_status: "proposed" as const,
        rationale: "A surveyed mount transform and calibration report are required.",
        evidence: [],
        reviewer_id: "reviewer-1",
        decided_at: "2026-09-19T12:00:00Z",
      },
    };

    expect(spatialPlacementContextRows(reviewed)).toContain(
      "Review · Revision requested: A surveyed mount transform and calibration report are required.",
    );
  });

  it("summarizes propagated engineering uncertainty without hiding the axes", async () => {
    const { spatialPlacementContextRows } = await import("./spatialPlacements");
    const quantified = {
      ...placement,
      uncertainty: {
        status: "quantified" as const,
        distribution: "gaussian_se3" as const,
        propagation_method: "first_order_independent_gaussian_se3",
        contributing_transform_ids: ["transform-1", "transform-2"],
        translation_sigma_m: [0.01, 0.02, 0.03] as [number, number, number],
        rotation_sigma_degrees: [1, 2, 3] as [number, number, number],
      },
    };

    expect(spatialPlacementContextRows(quantified)).toContain(
      "Placement uncertainty · 1σ · translation 0.01m / 0.02m / 0.03m · rotation 1° / 2° / 3°",
    );
  });
});
