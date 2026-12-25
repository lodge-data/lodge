import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { LineLayer } from "@deck.gl/layers";
import { ScenegraphLayer, SimpleMeshLayer } from "@deck.gl/mesh-layers";
import { CubeGeometry } from "@luma.gl/engine";

import type { SpatialComparison } from "./spatialComparison";
import type {
  SpatialEntityBoxGeometry,
  SpatialEntityPlacement,
} from "./spatialPlacements";

const BASELINE_BOX = new CubeGeometry({
  id: "spatial-comparison-baseline-box",
});

export function createSpatialComparisonLayers(
  comparison: SpatialComparison | null,
  scenegraphs: ReadonlyMap<string, unknown>,
) {
  if (!comparison) return [];
  const changedIds = new Set(
    comparison.movements.map((movement) => movement.entityId),
  );
  const disappearedIds = new Set(
    comparison.disappeared.map((placement) => placement.entity_id),
  );
  const visibleBaseline = comparison.baseline.filter(
    (placement) =>
      changedIds.has(placement.entity_id) ||
      disappearedIds.has(placement.entity_id),
  );
  const boxes = visibleBaseline.filter(
    (
      placement,
    ): placement is SpatialEntityPlacement & {
      geometry: SpatialEntityBoxGeometry;
    } => placement.geometry.kind === "box",
  );
  const scenegraphLayers = visibleBaseline.flatMap((placement) => {
    if (placement.geometry.kind !== "glb") return [];
    const scenegraph = scenegraphs.get(placement.geometry.url);
    if (!scenegraph) return [];
    return [
      new ScenegraphLayer<SpatialEntityPlacement>({
        id: `spatial-comparison-scene-${placement.entity_id}`,
        data: [placement],
        scenegraph,
        coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
        getPosition: (item) => item.position,
        getOrientation: (item) => {
          const [roll, pitch, yaw] = item.orientation_degrees;
          return [pitch, yaw, roll];
        },
        getColor: disappearedIds.has(placement.entity_id)
          ? [248, 113, 113, 125]
          : [167, 139, 250, 95],
        _lighting: "flat",
        pickable: false,
      }),
    ];
  });

  return [
    new SimpleMeshLayer<SpatialEntityPlacement>({
      id: "spatial-comparison-baseline-geometry",
      data: boxes,
      mesh: BASELINE_BOX,
      coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
      getPosition: (placement) => placement.position,
      getScale: (placement) => {
        if (placement.geometry.kind !== "box") return [1, 1, 1];
        return placement.geometry.dimensions_m.map((value) => value / 2) as [
          number,
          number,
          number,
        ];
      },
      getOrientation: (placement) => {
        const [roll, pitch, yaw] = placement.orientation_degrees;
        return [pitch, yaw, roll];
      },
      getColor: (placement) =>
        disappearedIds.has(placement.entity_id)
          ? [248, 113, 113, 125]
          : [167, 139, 250, 95],
      pickable: false,
    }),
    ...scenegraphLayers,
    new LineLayer({
      id: "spatial-comparison-movements",
      data: comparison.movements,
      coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
      getSourcePosition: (movement) => movement.from,
      getTargetPosition: (movement) => movement.to,
      getColor: [196, 181, 253, 220],
      getWidth: 2,
      widthUnits: "pixels",
      widthMinPixels: 1.5,
      pickable: false,
      parameters: { depthCompare: "always" },
    }),
  ];
}
