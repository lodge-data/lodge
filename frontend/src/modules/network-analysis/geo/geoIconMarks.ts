/**
 * Entity-type icons as marks on the map.
 *
 * A dot says a facility is HERE. An icon says a refinery is here. That is the
 * whole difference, and it only pays where the glyph is legible -- which is
 * what ``geoMarkMode`` decides and this module assumes has already been
 * decided.
 *
 * WHAT GETS AN ICON IS THE TYPE, NOT THE ENTITY. ``EntityTypeDefinition.icon``
 * is a declaration an operator makes once per type. A type that declares none
 * keeps the plain disc, in the SAME frame as the types that have one: this is
 * not a swap, and a project that has bound icons to two of its nine types gets
 * icons on two of them and dots on the rest. Anything else would make an
 * operator's failure to fill in a field look like data that is not there.
 *
 * THE COLOUR CHANNEL SURVIVES. The glyphs are white masks and ``getColor``
 * tints them per mark, so the fill colour the scene already computed -- object
 * state, entity type, a property ramp, whatever the operator selected -- lands
 * on the icon exactly as it landed on the disc. The icon adds a channel; it
 * replaces none.
 */

import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { IconLayer, ScatterplotLayer } from "@deck.gl/layers";

import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { geoIconRadiusPx } from "./geoMarkMode";
import type { GeoIconAtlas } from "./geoIconAtlas";
import type { GeoTheme } from "./geoBasemap";
import type { GeoNodeBinaryData, GeoScene } from "./geoScene";

export const GEO_ICON_LAYER_ID = "network-geo-icons";
export const GEO_ICON_BACKGROUND_LAYER_ID = "network-geo-icon-backgrounds";

const GEO_ICON_INK: [number, number, number, number] = [255, 255, 255, 255];
const GEO_ICON_OUTLINE: Record<GeoTheme, [number, number, number, number]> = {
  dark: [6, 9, 16, 255],
  light: [30, 41, 59, 255],
};

/**
 * The marks that will be drawn as icons, in deck's binary form.
 *
 * ``iconNames`` is a parallel array rather than a field on a record per node,
 * because ``IconLayer`` reads ``getIcon`` per object and the cheapest object to
 * give it is an index. Positions are Float64 for the reason the disc layer's
 * are: a Float32 longitude quantizes to about a metre at the meridian and
 * nearly two past 128 degrees, which would put a mark on the wrong side of a
 * building it is meant to name.
 */
export interface GeoIconMarks {
  length: number;
  positions: Float64Array;
  colors: Uint8ClampedArray;
  /** Icon name per mark, aligned with the buffers above. */
  names: string[];
  /** Index into the SCENE for each mark, so a pick resolves to the entity
   *  rather than to a position in this subset. */
  sceneIndices: Int32Array;
}

export function filterGeoIconMarks(
  marks: GeoIconMarks,
  include: (sceneIndex: number, iconName: string) => boolean,
): GeoIconMarks | null {
  let count = 0;
  for (let index = 0; index < marks.length; index += 1) {
    if (include(marks.sceneIndices[index], marks.names[index])) count += 1;
  }
  if (count === 0) return null;
  const filtered: GeoIconMarks = {
    length: count,
    positions: new Float64Array(count * 3),
    colors: new Uint8ClampedArray(count * 4),
    names: new Array<string>(count),
    sceneIndices: new Int32Array(count),
  };
  let target = 0;
  for (let source = 0; source < marks.length; source += 1) {
    if (!include(marks.sceneIndices[source], marks.names[source])) continue;
    filtered.positions.set(
      marks.positions.subarray(source * 3, source * 3 + 3),
      target * 3,
    );
    filtered.colors.set(
      marks.colors.subarray(source * 4, source * 4 + 4),
      target * 4,
    );
    filtered.names[target] = marks.names[source];
    filtered.sceneIndices[target] = marks.sceneIndices[source];
    target += 1;
  }
  return filtered;
}

export interface BuildGeoIconMarksOptions {
  scene: GeoScene;
  /** Entity type name to declared Tabler icon name. Types absent from this map
   *  keep their disc. */
  iconByType: ReadonlyMap<string, string>;
  /** Nodes eligible to be drawn at all, from the scene's own placement pass.
   *  Passing them in rather than recomputing keeps this module out of the
   *  question of what "placed" means. */
  indices: readonly number[];
}

/**
 * Split the scene's placed nodes into the ones that carry an icon.
 *
 * Returns null when none do, which is the common case and is what keeps a
 * deployment that has declared no icons from allocating anything at all.
 */
export function buildGeoIconMarks({
  scene,
  iconByType,
  indices,
}: BuildGeoIconMarksOptions): GeoIconMarks | null {
  if (iconByType.size === 0) return null;
  // Counted before allocating: the alternative is growing four typed arrays,
  // and at a full window the copying costs more than the second pass does.
  let count = 0;
  for (const index of indices) {
    if (iconByType.has(scene.getNodeEntityType(index))) count += 1;
  }
  if (count === 0) return null;

  const marks: GeoIconMarks = {
    length: count,
    positions: new Float64Array(count * 3),
    colors: new Uint8ClampedArray(count * 4),
    names: new Array<string>(count),
    sceneIndices: new Int32Array(count),
  };
  let cursor = 0;
  for (const index of indices) {
    const icon = iconByType.get(scene.getNodeEntityType(index));
    if (!icon) continue;
    const from = index * 3;
    const to = cursor * 3;
    marks.positions[to] = scene.nodePositions[from] ?? 0;
    marks.positions[to + 1] = scene.nodePositions[from + 1] ?? 0;
    // THE SCENE'S OWN ALTITUDE, not zero. This said zero, and correctly, when
    // nothing in the pane carried an elevation. Then the elevation work landed:
    // the disc buffer gained absolute ground metres and this layer was handed
    // the same modelMatrix, which translates z by MINUS the scene plane. A
    // zero here plus that matrix drew every icon a full scene plane BELOW the
    // ground -- 263 m at the seeded fleet, which is 117 px low at zoom 13 and
    // off the screen entirely by zoom 16.
    //
    // The buffer and the matrix are two halves of one correction and neither
    // is meaningful alone. A layer that takes the matrix must carry the
    // altitude it corrects.
    marks.positions[to + 2] = scene.nodePositions[from + 2] ?? 0;
    const colorFrom = index * 4;
    const colorTo = cursor * 4;
    marks.colors[colorTo] = scene.nodeFillColors[colorFrom] ?? 255;
    marks.colors[colorTo + 1] = scene.nodeFillColors[colorFrom + 1] ?? 255;
    marks.colors[colorTo + 2] = scene.nodeFillColors[colorFrom + 2] ?? 255;
    marks.colors[colorTo + 3] = scene.nodeFillColors[colorFrom + 3] ?? 255;
    marks.names[cursor] = icon;
    marks.sceneIndices[cursor] = index;
    cursor += 1;
  }
  return marks;
}

/** The icon names a set of marks actually uses, which is what the atlas is
 *  built from. Distinct and sorted, so it is the atlas KEY as well. */
export function geoIconNamesInUse(marks: GeoIconMarks): string[] {
  return [...new Set(marks.names)].sort();
}

/**
 * The disc layer's data with the icon-drawn nodes suppressed.
 *
 * Without this every icon has a disc behind it: the scatterplot draws all of
 * the scene's nodes and knows nothing about which of them a second layer is
 * also drawing. A ring peeking out from behind a glyph reads as a rendering
 * artifact, and at a dense site it reads as two marks.
 *
 * Suppressed by ZEROING radius and line width rather than by gathering a
 * subset, because the other four buffers are reused BY REFERENCE: only the two
 * that change are copied, so a 200k-node window allocates two Float32Arrays
 * instead of re-gathering positions and colours it already has. Both are
 * zeroed, not just the radius -- a stroked circle of radius zero still draws
 * its outline, which is a visible dot exactly where the icon is.
 */
/** The scene indices drawn as a glyph, as a set.
 *
 * Every layer built from the scene has to honour this, not just the base disc
 * layer. The focus layer that selection adds is built from ``scene`` directly,
 * so without this it restored the original radius and drew a disc ON TOP of the
 * glyph -- clicking a facility turned its icon back into a dot. */
export function iconSuppressedIndices(marks: GeoIconMarks): Set<number> {
  const suppressed = new Set<number>();
  for (let cursor = 0; cursor < marks.length; cursor += 1) {
    suppressed.add(marks.sceneIndices[cursor]);
  }
  return suppressed;
}

export function discDataSuppressingIcons(
  scene: GeoScene,
  marks: GeoIconMarks,
): GeoNodeBinaryData {
  const radii = Float32Array.from(scene.nodeMarkRadii);
  const lineWidths = Float32Array.from(scene.nodeLineWidths);
  for (let cursor = 0; cursor < marks.length; cursor += 1) {
    const index = marks.sceneIndices[cursor];
    radii[index] = 0;
    lineWidths[index] = 0;
  }
  return {
    length: scene.nodeAttributes.length,
    attributes: {
      ...scene.nodeAttributes.attributes,
      getRadius: { value: radii, size: 1 },
      getLineWidth: { value: lineWidths, size: 1 },
    },
  };
}

export interface GeoIconLayerOptions {
  marks: GeoIconMarks;
  atlas: GeoIconAtlas;
  /** Given the SCENE index, so the caller resolves an entity id the same way
   *  it does for a disc. */
  onClick?: (sceneIndex: number) => void;
  id?: string;
  /** Same correction the discs take, and it MUST match theirs: an icon and the
   *  dot it stands in for are the same mark, so a matrix on one and not the
   *  other would put them at different heights over the same facility. */
  modelMatrix?: number[];
  theme?: GeoTheme;
  zoom?: number;
}

function markPosition(marks: GeoIconMarks, index: number) {
  return [
    marks.positions[index * 3],
    marks.positions[index * 3 + 1],
    marks.positions[index * 3 + 2],
  ] as [number, number, number];
}

function markColor(marks: GeoIconMarks, index: number) {
  return [
    marks.colors[index * 4],
    marks.colors[index * 4 + 1],
    marks.colors[index * 4 + 2],
    marks.colors[index * 4 + 3],
  ] as [number, number, number, number];
}

export function createGeoIconBackgroundLayer({
  marks,
  onClick,
  id = GEO_ICON_BACKGROUND_LAYER_ID,
  modelMatrix,
  theme = "dark",
  zoom = 11,
}: GeoIconLayerOptions) {
  const radius = geoIconRadiusPx(zoom);
  return new ScatterplotLayer({
    id,
    modelMatrix: modelMatrix as never,
    data: marks as never,
    getPosition: (_: unknown, { index }: { index: number }) =>
      markPosition(marks, index),
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    radiusUnits: "pixels",
    getRadius: radius,
    filled: true,
    stroked: true,
    getFillColor: (_: unknown, { index }: { index: number }) =>
      markColor(marks, index),
    getLineColor: GEO_ICON_OUTLINE[theme],
    getLineWidth: radius >= 12 ? 3 : 2,
    lineWidthUnits: "pixels",
    billboard: true,
    parameters: GEO_OVERLAY_PARAMETERS,
    pickable: Boolean(onClick),
    onClick: onClick
      ? (info: { index: number }) => {
          if (info.index >= 0) onClick(marks.sceneIndices[info.index]);
        }
      : undefined,
  });
}

export function createGeoIconLayer({
  marks,
  atlas,
  onClick,
  id = GEO_ICON_LAYER_ID,
  modelMatrix,
  zoom = 11,
}: GeoIconLayerOptions) {
  return new IconLayer({
    id,
    // deck types this as a math.gl Matrix4Like; a plain 16-number array is the
    // documented column-major form and is what the project module multiplies.
    modelMatrix: modelMatrix as never,
    // The marks object itself, never a fresh wrapper: deck compares ``data`` by
    // reference and a new literal re-uploads every attribute -- the single most
    // expensive mistake available in this file.
    data: marks as never,
    // deck reads a typed length rather than iterating when data is not an
    // array, and these accessors index the parallel buffers directly.
    getPosition: (_: unknown, { index }: { index: number }) =>
      markPosition(marks, index),
    getIcon: (_: unknown, { index }: { index: number }) => marks.names[index],
    getColor: GEO_ICON_INK,
    getSize: Math.round(geoIconRadiusPx(zoom) * 1.25),
    // deck's types want a Texture here; a canvas is one of the sources it
    // actually accepts at runtime (``IconManager`` passes it straight to
    // ``device.createTexture``) and is the only one available offline, since
    // every URL form would be a request this pane may not make.
    iconAtlas: atlas.image as never,
    iconMapping: atlas.mapping,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    // Pixels, for the reason the discs' radius is in pixels: a facility has no
    // extent in degrees, and a world-sized glyph would be an area claim the
    // data never made.
    sizeUnits: "pixels",
    // Camera-facing, so a tilted camera does not lay the glyph flat on the
    // ground and foreshorten it into an unreadable smear.
    billboard: true,
    // Without this the ground and the buildings clip every mark; see
    // ``geoDepth`` for why the marks take the opposite stance to real geometry.
    parameters: GEO_OVERLAY_PARAMETERS,
    pickable: Boolean(onClick),
    onClick: onClick
      ? (info: { index: number }) => {
          if (info.index >= 0) onClick(marks.sceneIndices[info.index]);
        }
      : undefined,
  });
}
