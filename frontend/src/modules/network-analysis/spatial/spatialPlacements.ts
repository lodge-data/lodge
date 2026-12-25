import type { PickingInfo } from "@deck.gl/core";
import { TextLayer } from "@deck.gl/layers";
import { ScenegraphLayer, SimpleMeshLayer } from "@deck.gl/mesh-layers";
import { CubeGeometry } from "@luma.gl/engine";
import { defineSourceText } from "@/lib/i18n";
import type { SpatialDisplayMode } from "./spatialCanvasTypes";

export interface SpatialEntityBoxGeometry {
  kind: "box";
  dimensions_m: [number, number, number];
}

export interface SpatialEntityGlbGeometry {
  kind: "glb";
  url: string;
  /** The project file this geometry was bound from; a revision re-binds by file. */
  source_file_id: string;
  visual_node_bindings: SpatialVisualNodeBinding[];
  local_bounds_m?: {
    center: [number, number, number];
    dimensions: [number, number, number];
    basis: "source_visual_aabb";
  };
}

export interface SpatialVisualNodeBinding {
  entity_id: string;
  node_path: string[];
}

export interface SpatialPlacementAssurance {
  status:
    | "accepted"
    | "accepted_unlocated"
    | "manual_assertion"
    | "proposed"
    | "review_required";
  geometry_fidelity: "source_geometry" | "parametric_envelope";
  geometry_review_status: string;
  placement_review_status: string;
  placement_evidence: "source_located" | "projection_only";
}

export interface SpatialPlacementReview {
  id: string;
  decision: "accept" | "reject" | "request_revision";
  effective_status: "accepted" | "rejected" | "proposed";
  rationale: string;
  evidence: Array<Record<string, unknown>>;
  reviewer_id: string | null;
  decided_at: string;
}

export type SpatialPlacementUncertainty =
  | {
      status: "unknown";
      reason?: "missing_source_uncertainty" | "incompatible_distributions";
      missing_transform_ids?: string[];
    }
  | {
      status: "quantified";
      distribution: "gaussian_se3" | "bounded_se3";
      propagation_method: string;
      contributing_transform_ids: string[];
      translation_sigma_m?: [number, number, number];
      rotation_sigma_degrees?: [number, number, number];
      translation_half_width_m?: [number, number, number];
      rotation_half_width_degrees?: [number, number, number];
    };

export interface SpatialEntityPlacement {
  id: string;
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  position: [number, number, number];
  orientation_degrees: [number, number, number];
  geometry: SpatialEntityBoxGeometry | SpatialEntityGlbGeometry;
  render_mode: "overlay_and_reconstruction" | "reconstruction_only";
  frame_path_entity_ids: string[];
  observed_at: string | null;
  confidence: number | null;
  assurance?: SpatialPlacementAssurance;
  placement_review?: SpatialPlacementReview | null;
  uncertainty?: SpatialPlacementUncertainty;
  color: string | null;
  icon: string | null;
}

export function isSpatialPlacementProvisional(
  placement: SpatialEntityPlacement,
): boolean {
  const assurance = placement.assurance;
  return (
    !assurance ||
    (assurance.status !== "accepted" &&
      assurance.status !== "accepted_unlocated") ||
    assurance.geometry_fidelity === "parametric_envelope"
  );
}

export function spatialPlacementAssuranceLabel(
  placement: SpatialEntityPlacement,
): string {
  switch (placement.assurance?.status) {
    case "accepted":
      return placement.assurance.geometry_fidelity === "source_geometry"
        ? defineSourceText("Accepted placement")
        : defineSourceText("Accepted placement · simplified geometry");
    case "accepted_unlocated":
      return placement.assurance.geometry_fidelity === "parametric_envelope"
        ? defineSourceText("Unverified envelope placement")
        : defineSourceText("Accepted placement · source detail missing");
    case "manual_assertion":
      return defineSourceText("Manual placement assertion");
    case "proposed":
      return defineSourceText("Proposed placement");
    case "review_required":
      return defineSourceText("Placement needs review");
    default:
      return defineSourceText("Placement assurance unavailable");
  }
}

export function spatialPlacementContextRows(
  placement: SpatialEntityPlacement,
): string[] {
  const fidelity =
    placement.assurance?.geometry_fidelity === "source_geometry"
      ? "Geometry · source model"
      : "Geometry · simplified envelope, not detailed CAD";
  const rows = [spatialPlacementAssuranceLabel(placement), fidelity];
  if (placement.placement_review) {
    const decision =
      placement.placement_review.decision === "request_revision"
        ? "Revision requested"
        : placement.placement_review.decision === "accept"
          ? "Accepted"
          : "Rejected";
    rows.push(`Review · ${decision}: ${placement.placement_review.rationale}`);
  }
  if (placement.uncertainty?.status === "quantified") {
    const translation =
      placement.uncertainty.translation_sigma_m ??
      placement.uncertainty.translation_half_width_m;
    const rotation =
      placement.uncertainty.rotation_sigma_degrees ??
      placement.uncertainty.rotation_half_width_degrees;
    const qualifier =
      placement.uncertainty.distribution === "gaussian_se3" ? "1σ" : "bounded";
    rows.push(
      `Placement uncertainty · ${qualifier} · translation ${formatUncertaintyVector(translation, "m")} · rotation ${formatUncertaintyVector(rotation, "°")}`,
    );
  } else {
    rows.push("Placement uncertainty · not quantified");
  }
  if (isSpatialPlacementProvisional(placement)) {
    rows.push(
      "Concept review only · not verification or qualification evidence",
    );
  }
  return rows;
}

function formatUncertaintyVector(
  values: [number, number, number] | undefined,
  unit: string,
): string {
  return values
    ? values.map((value) => `${Number(value.toPrecision(3))}${unit}`).join(" / ")
    : "unavailable";
}

export function isSpatialPlacementVisible(
  displayMode: SpatialDisplayMode,
  placement: SpatialEntityPlacement | undefined,
): boolean {
  if (displayMode === "scan") return false;
  return !(
    displayMode === "overlay" &&
    placement?.render_mode === "reconstruction_only"
  );
}

function geometryIdentity(placement: SpatialEntityPlacement): string {
  return placement.geometry.kind === "glb"
    ? `glb:${placement.geometry.url}:${JSON.stringify(placement.geometry.visual_node_bindings)}`
    : "box";
}

export function spatialObjectSetKey(
  placements: readonly SpatialEntityPlacement[],
  baseline: readonly SpatialEntityPlacement[] = [],
): string {
  return [
    ...baseline.map(
      (placement) =>
        `baseline:${placement.entity_id}:${geometryIdentity(placement)}`,
    ),
    ...placements.map(
      (placement) =>
        `current:${placement.entity_id}:${geometryIdentity(placement)}`,
    ),
  ]
    .sort()
    .join("|");
}

const ENTITY_BOX = new CubeGeometry({ id: "spatial-entity-box" });

function color(value: string | null): [number, number, number, number] {
  const match = value?.match(/^#([\da-f]{2})([\da-f]{2})([\da-f]{2})$/i);
  return match
    ? [
        Number.parseInt(match[1], 16),
        Number.parseInt(match[2], 16),
        Number.parseInt(match[3], 16),
        235,
      ]
    : [56, 189, 248, 235];
}

function placementColor(
  placement: SpatialEntityPlacement,
): [number, number, number, number] {
  return isSpatialPlacementProvisional(placement)
    ? [245, 158, 11, 155]
    : color(placement.color);
}

export function createSpatialPlacementLayers(
  placements: readonly SpatialEntityPlacement[],
  selectedEntityId: string | null,
  onSelectEntity?: (entityId: string | null) => void,
  scenegraphs: ReadonlyMap<string, unknown> = new Map(),
) {
  const select = (info: PickingInfo<SpatialEntityPlacement>) => {
    if (info.object) onSelectEntity?.(info.object.entity_id);
    return Boolean(info.object);
  };

  const boxes = placements.filter(
    (
      placement,
    ): placement is SpatialEntityPlacement & {
      geometry: SpatialEntityBoxGeometry;
    } => placement.geometry.kind === "box",
  );
  const scenegraphLayers = placements.flatMap((placement) => {
    if (placement.geometry.kind !== "glb") return [];
    const scenegraph = scenegraphs.get(placement.geometry.url);
    if (!scenegraph) return [];
    return [
      new ScenegraphLayer<SpatialEntityPlacement>({
        id: `spatial-entity-scene-${placement.entity_id}`,
        data: [placement],
        scenegraph,
        getPosition: (item) => item.position,
        getOrientation: (item) => {
          const [roll, pitch, yaw] = item.orientation_degrees;
          return [pitch, yaw, roll];
        },
        getColor:
          placement.entity_id === selectedEntityId
            ? isSpatialPlacementProvisional(placement)
              ? [250, 204, 21, 175]
              : [250, 204, 21, 255]
            : placementColor(placement),
        _lighting: "flat",
        pickable: true,
        onClick: select,
      }),
    ];
  });

  return [
    new SimpleMeshLayer<SpatialEntityPlacement>({
      id: "spatial-entity-geometry",
      data: boxes,
      mesh: ENTITY_BOX,
      getPosition: (placement) => placement.position,
      getScale: (placement) =>
        placement.geometry.kind === "box"
          ? (placement.geometry.dimensions_m.map((value) => value / 2) as [
              number,
              number,
              number,
            ])
          : [1, 1, 1],
      getOrientation: (placement) => {
        const [roll, pitch, yaw] = placement.orientation_degrees;
        return [pitch, yaw, roll];
      },
      getColor: (placement) =>
        placement.entity_id === selectedEntityId
          ? isSpatialPlacementProvisional(placement)
            ? [250, 204, 21, 175]
            : [250, 204, 21, 255]
          : placementColor(placement),
      pickable: true,
      material: {
        ambient: 0.55,
        diffuse: 0.65,
        shininess: 24,
        specularColor: [80, 90, 110],
      },
      onClick: select,
    }),
    ...scenegraphLayers,
    new TextLayer<SpatialEntityPlacement>({
      id: "spatial-entity-labels",
      data: placements,
      getPosition: (placement) => placement.position,
      getText: (placement) => placement.canonical_name,
      getColor: [226, 232, 240, 255],
      getSize: 11,
      sizeUnits: "pixels",
      getPixelOffset: [0, -14],
      getTextAnchor: "middle",
      getAlignmentBaseline: "bottom",
      background: true,
      getBackgroundColor: [9, 12, 18, 205],
      backgroundPadding: [3, 1],
      billboard: true,
      pickable: true,
      parameters: { depthCompare: "always" },
      onClick: select,
    }),
  ];
}
