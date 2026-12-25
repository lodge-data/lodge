import type { Layer } from "@deck.gl/core";

import { DRAWN_ZONES_LAYER_ID } from "./drawing/layers";

interface GeoLayerStackInput {
  graticuleLayer: Layer | null;
  imageryLayer: Layer | null;
  siteModelLayers: readonly Layer[];
  tiles3dLayer: Layer | null;
  /** Shapes raised to a declared height: solids, so with the site models. */
  extrudedZoneLayer: Layer | null;
  arcLayers: readonly Layer[] | null;
  clusterLayers: readonly Layer[] | null;
  alertLayers: readonly Layer[] | null;
  trailLayers: readonly Layer[];
  courseOfActionLayers: readonly Layer[];
  showCourseOfActions: boolean;
  drawingLayers: readonly Layer[] | null;
  nodeLayers: readonly Layer[] | null;
  iconLayers: readonly Layer[] | null;
  actionRingLayers: readonly Layer[];
  labelLayers: readonly Layer[] | null;
  spiderfyLayers: readonly Layer[] | null;
  movingMarkLayers: readonly Layer[];
  annotationLayers: readonly Layer[];
  groundModelMatrix: readonly number[];
}

function withGroundModelMatrix(
  layer: Layer,
  groundModelMatrix: readonly number[],
): Layer {
  return layer.clone({ modelMatrix: groundModelMatrix as never });
}

/**
 * Compose the geographic analytical canvas from ground context up to edit
 * chrome. The order is product behaviour: a later layer must remain visible
 * and pickable over every earlier family.
 */
export function buildGeoLayerStack(input: GeoLayerStackInput): Layer[] {
  const next: Layer[] = [];
  if (input.graticuleLayer) next.push(input.graticuleLayer);
  if (input.imageryLayer) next.push(input.imageryLayer);
  next.push(...input.siteModelLayers);
  if (input.tiles3dLayer) next.push(input.tiles3dLayer);
  if (input.extrudedZoneLayer) next.push(input.extrudedZoneLayer);
  if (input.arcLayers) next.push(...input.arcLayers);
  if (input.clusterLayers) next.push(...input.clusterLayers);
  if (input.alertLayers) next.push(...input.alertLayers);
  next.push(...input.trailLayers);
  if (input.showCourseOfActions) next.push(...input.courseOfActionLayers);

  // The translucent region wash groups an area but may not tint or obscure
  // the entities inside it. Only that fill moves below object marks; region
  // outlines, names and handles remain direct-manipulation chrome above them.
  const regionFill = input.drawingLayers?.find(
    (layer) => layer.id === DRAWN_ZONES_LAYER_ID,
  );
  if (regionFill) {
    next.push(withGroundModelMatrix(regionFill, input.groundModelMatrix));
  }

  if (input.nodeLayers) next.push(...input.nodeLayers);
  if (input.iconLayers) next.push(...input.iconLayers);
  next.push(...input.actionRingLayers);
  if (input.labelLayers) next.push(...input.labelLayers);
  next.push(...input.movingMarkLayers);
  // Spiderfied proxies must stay clickable over their own stack's labels
  // and over the history marks they may be standing in for.
  if (input.spiderfyLayers) next.push(...input.spiderfyLayers);

  if (input.drawingLayers) {
    next.push(
      ...input.drawingLayers
        .filter((layer) => layer.id !== DRAWN_ZONES_LAYER_ID)
        .map((layer) => withGroundModelMatrix(layer, input.groundModelMatrix)),
    );
  }
  next.push(
    ...input.annotationLayers.map((layer) =>
      withGroundModelMatrix(layer, input.groundModelMatrix),
    ),
  );
  return next;
}
