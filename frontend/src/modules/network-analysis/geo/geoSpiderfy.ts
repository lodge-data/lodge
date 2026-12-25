/**
 * Spiderfied fan-out for marks that share one coordinate.
 *
 * Identically-geocoded entities (everyone whose hometown is the same town)
 * stack into a single click target no zoom can separate. Past
 * ``SPIDERFY_MIN_ZOOM`` the points mode fans every coincident stack in view
 * into a golden-angle spiral of individually clickable proxies, each tethered
 * to the shared anchor; the clusters mode does the same for one bubble whose
 * expansion zoom exceeds the camera's ceiling (Supercluster's signal that its
 * members are coincident and no zoom level will ever split them).
 *
 * The proxies are their own layers over the untouched scene buffers: the
 * originals stay where they are underneath the anchor, so nothing re-uploads
 * and collapsing is layer removal.
 *
 * One mechanism for every mark: a group holds members, so a placed dot and
 * a location-history mark on one coordinate are one stack, and each proxy
 * names its entity so a pick resolves like the mark it stands in for.
 */

import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { LineLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";

import {
  mercatorWorldSize,
  nearbyPositionKey,
  positionKey,
} from "./geoCoordinates";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import type { GeoAssetMarkFill } from "./geoAssetMarkKey";
import type { GeoAssetMark } from "./geoAssetMarks";
import { geoHistoryMarkRows } from "./geoHistory";
import type { GeoScene } from "./geoScene";
import { placedNodeIndices } from "./geoScene";
import {
  groundMoved,
  groundedPosition,
  type GeoMarkPosition,
  type GroundedPosition,
} from "./geoGround";
import type { TerrainGround } from "./useGeoTerrainElevations";
import { GEO_ACTION_RING_COLOR } from "./geoActionStyle";

/** Points-mode fan-out threshold: close enough that one town fills the frame,
 *  so a spiral reads as detail rather than clutter. */
export const SPIDERFY_MIN_ZOOM = 11;
/** Legs per stack. Beyond this a "+N more" marker closes the spiral: a
 *  400-athlete metro would otherwise draw a furball no one can read. The cap
 *  is stated on the map, never silent. */
export const SPIDERFY_MAX_LEGS = 80;

/** Proxy discs are marks, not crumbs: near the base marks' size, with the
 *  same stroked treatment, so a fanned stack reads as the entities it holds
 *  rather than as satellite debris around a blob. */
const PROXY_RADIUS_PX = 8;
const PROXY_STROKE_PX = 1.5;
const PROXY_SELECTED_STROKE_PX = 3;
/** The shared true location, kept visible as a small hub once the members'
 *  own marks are suppressed: the legs need something to converge on. */
const ANCHOR_HUB_RADIUS_PX = 3;
/** Small stacks fan into a ring; past this the ring's circumference cannot
 *  hold the proxies at readable spacing and the fan becomes a spiral. */
const CIRCLE_MAX_LEGS = 9;
const CIRCLE_BASE_PX = 36;
const CIRCLE_GROWTH_PX = 2.5;
/** Archimedean spiral tuning: target separation along the arc, the radius the
 *  spiral starts at, and how fast it opens per full turn. */
const SPIRAL_FOOT_SEPARATION_PX = 24;
const SPIRAL_START_PX = 30;
const SPIRAL_GROWTH_PX = 26;

export interface SpiderfyMember {
  entityId: string;
  color: [number, number, number];
  /** The scene index for a placed dot; null for a location-history mark. */
  nodeIndex: number | null;
  /** What the mark asserts, for the card: a history place names its dates. */
  contextRows?: string[];
}

/** A member with the coordinate it stands on, before stacking. */
export interface PositionedMember extends SpiderfyMember {
  position: [number, number];
}

export interface SpiderfyGroup {
  members: SpiderfyMember[];
  /** The shared coordinate; a height once ``groundedSpiderfyGroups`` ran. */
  anchor: GeoMarkPosition;
}

/** A group standing on the ground: what the layers are built from. */
export interface GroundedSpiderfyGroup extends SpiderfyGroup {
  anchor: GroundedPosition;
}

/**
 * Every group on the drawn ground under its anchor, or on ``fallback`` while
 * the mesh cannot answer. The whole fan shares its anchor's height, since its
 * legs are a few dozen pixels long. Returns ``previous`` when it grounded the
 * same groups and no anchor moved past the tolerance, so a settle that moved
 * nothing does not rebuild the layers.
 */
export function groundedSpiderfyGroups(
  groups: readonly SpiderfyGroup[],
  ground: TerrainGround,
  fallback: number,
  previous: GroundedSpiderfyGroup[] | null,
): GroundedSpiderfyGroup[] {
  const anchors = groups.map((group) => groundedPosition(ground, group.anchor, fallback));
  if (
    previous &&
    previous.length === groups.length &&
    previous.every((group, index) => group.members === groups[index]?.members) &&
    !groundMoved(previous.map((group) => group.anchor), anchors)
  ) {
    return previous;
  }
  return groups.map((group, index) => ({ ...group, anchor: anchors[index]! }));
}

/** Every coincident stack among ``members`` (two or more on one coordinate). */
export function spiderfyStacks(members: readonly PositionedMember[]): SpiderfyGroup[] {
  const byKey = new Map<string, SpiderfyGroup>();
  for (const { position, ...member } of members) {
    const key = positionKey(position[0], position[1]);
    const group = byKey.get(key);
    if (group) group.members.push(member);
    else byKey.set(key, { members: [member], anchor: [position[0], position[1]] });
  }
  return [...byKey.values()].filter((group) => group.members.length >= 2);
}

const placedCache = new WeakMap<GeoScene, PositionedMember[]>();

/** The scene's visible placed dots as members. Placed means "has a
 *  coordinate", not "visible": hidden and filtered nodes are baked with
 *  radius 0 and must not fan out. Computed once per scene. */
export function placedMembers(scene: GeoScene): PositionedMember[] {
  const cached = placedCache.get(scene);
  if (cached) return cached;
  const members = sceneMembers(
    scene,
    placedNodeIndices(scene).filter((index) => (scene.nodeMarkRadii[index] ?? 0) > 0),
  );
  placedCache.set(scene, members);
  return members;
}

/** Scene indices as members, for a bubble whose leaves share one coordinate. */
export function sceneMembers(scene: GeoScene, indices: readonly number[]): PositionedMember[] {
  return indices.map((index) => {
    const colorOffset = index * 4;
    return {
      entityId: scene.getNodeId(index),
      color: [
        scene.nodeFillColors[colorOffset] ?? 0,
        scene.nodeFillColors[colorOffset + 1] ?? 0,
        scene.nodeFillColors[colorOffset + 2] ?? 0,
      ],
      nodeIndex: index,
      position: [scene.nodePositions[index * 3] ?? 0, scene.nodePositions[index * 3 + 1] ?? 0],
    };
  });
}

/** Location-history marks as members, each carrying its dates for the card. */
export function markMembers(
  marks: readonly GeoAssetMark[],
  fill: GeoAssetMarkFill,
): PositionedMember[] {
  return marks.map((mark) => {
    const [r, g, b] = fill(mark);
    return {
      entityId: mark.entityId,
      color: [r, g, b],
      nodeIndex: null,
      contextRows: geoHistoryMarkRows(mark),
      position: [mark.position[0], mark.position[1]],
    };
  });
}

/** Where the scene places each entity, as a ``nearbyPositionKey``: the key
 *  ``marksAwayFromPlacement`` compares a history mark against. */
export function placedPositionKeys(scene: GeoScene): ReadonlyMap<string, string> {
  return new Map(
    placedMembers(scene).map((member) => [
      member.entityId,
      nearbyPositionKey(member.position[0], member.position[1]),
    ]),
  );
}

/** The members a fan actually shows, as entity ids -- the set every mark
 *  layer suppresses while the fan is open, so proxies REPLACE the stack
 *  instead of orbiting a blob of it. Overflow members past
 *  ``SPIDERFY_MAX_LEGS`` keep their stacked marks under the "+N" tally. */
export function spiderfiedMemberEntityIds(
  groups: readonly SpiderfyGroup[],
): Set<string> {
  const ids = new Set<string>();
  for (const group of groups) {
    for (const member of group.members.slice(0, SPIDERFY_MAX_LEGS)) {
      ids.add(member.entityId);
    }
  }
  return ids;
}

export function spiderfiedMemberIndices(
  groups: readonly SpiderfyGroup[],
): Set<number> {
  const indices = new Set<number>();
  for (const group of groups) {
    for (const member of group.members.slice(0, SPIDERFY_MAX_LEGS)) {
      if (member.nodeIndex !== null) indices.add(member.nodeIndex);
    }
  }
  return indices;
}

export function groupsInBounds(
  groups: SpiderfyGroup[],
  bounds: { minLon: number; minLat: number; maxLon: number; maxLat: number },
): SpiderfyGroup[] {
  return groups.filter(
    ({ anchor: [lon, lat] }) =>
      lon >= bounds.minLon &&
      lon <= bounds.maxLon &&
      lat >= bounds.minLat &&
      lat <= bounds.maxLat,
  );
}

/**
 * Pixel offsets for every leg of one fan-out, anchor-relative.
 *
 * Small stacks fan into an evenly spaced ring: at a glance a ring reads as
 * "these belong together" and no leg crosses another. Larger stacks walk an
 * Archimedean spiral -- consecutive proxies a constant distance apart along
 * an arc that opens outward -- so leg order follows the walk and adjacent
 * proxies stay adjacent, instead of the sunflower scatter a golden-angle
 * spiral gives (which placed neighbouring legs on opposite sides and read
 * as random shot).
 */
export function spiderfyOffsetsPx(count: number): [number, number][] {
  const offsets: [number, number][] = [];
  if (count <= CIRCLE_MAX_LEGS) {
    const radius = CIRCLE_BASE_PX + CIRCLE_GROWTH_PX * count;
    for (let leg = 0; leg < count; leg += 1) {
      const angle = (2 * Math.PI * leg) / count - Math.PI / 2;
      offsets.push([radius * Math.cos(angle), radius * Math.sin(angle)]);
    }
    return offsets;
  }
  let angle = 0;
  for (let leg = 0; leg < count; leg += 1) {
    const radius = SPIRAL_START_PX + (SPIRAL_GROWTH_PX * angle) / (2 * Math.PI);
    offsets.push([radius * Math.cos(angle), radius * Math.sin(angle)]);
    // Constant arc-length steps: the angular step shrinks as the radius
    // grows, which is what keeps the separation even along the whole walk.
    angle += SPIRAL_FOOT_SEPARATION_PX / Math.max(radius, 1);
  }
  return offsets;
}

/** Degrees per CSS pixel at this zoom, through the ONE mercator
 *  implementation (see the ``geoCoordinates`` header for why a second
 *  spelling of this projection is forbidden). Longitude is linear in
 *  mercator x; latitude takes the inverse mercator scale at the anchor,
 *  clamped away from the poles the way the projection itself clamps. */
function degreesPerPixel(zoom: number, latitude: number): [number, number] {
  const worldSize = mercatorWorldSize(zoom);
  const latRad = (latitude * Math.PI) / 180;
  const lonDeg = 360 / worldSize;
  const latDeg = (360 * Math.max(0.05, Math.cos(latRad))) / worldSize;
  return [lonDeg, latDeg];
}

interface SpiderfyDatum {
  position: GroundedPosition;
  anchor: GroundedPosition;
  color: [number, number, number, number];
  /** Named on the datum so every pick path (click, context menu) resolves a
   *  proxy the way it resolves the mark it stands in for. */
  entityId: string;
  contextRows?: string[];
}

interface SpiderfyOverflowDatum {
  position: GroundedPosition;
  hidden: number;
}

export interface SpiderfyLayerArgs {
  groups: GroundedSpiderfyGroup[];
  zoom: number;
  theme: string;
  idSuffix: string;
  /** The selected entity, for the emphasis stroke: with the member's own
   *  mark suppressed under the fan, the proxy is the only place the
   *  selection can show. */
  selectedEntityId?: string | null;
  actionableEntityIds?: ReadonlySet<string>;
  onSelectMember?: (pick: { entityId: string; contextRows?: string[] }) => void;
}

export function createSpiderfyLayers({
  groups,
  zoom,
  theme,
  idSuffix,
  selectedEntityId = null,
  actionableEntityIds,
  onSelectMember,
}: SpiderfyLayerArgs) {
  const proxies: SpiderfyDatum[] = [];
  const overflow: SpiderfyOverflowDatum[] = [];
  for (const group of groups) {
    const [lonPerPx, latPerPx] = degreesPerPixel(zoom, group.anchor[1]);
    const anchor = group.anchor;
    const height = anchor[2];
    const shown = group.members.slice(0, SPIDERFY_MAX_LEGS);
    // One extra slot when the stack overflows, so the "+N" marker continues
    // the walk instead of landing on the last proxy.
    const offsets = spiderfyOffsetsPx(
      Math.min(group.members.length, SPIDERFY_MAX_LEGS + 1),
    );
    shown.forEach((member, leg) => {
      const [dx, dy] = offsets[leg] ?? [0, 0];
      proxies.push({
        position: [
          group.anchor[0] + dx * lonPerPx,
          group.anchor[1] + dy * latPerPx,
          height,
        ],
        anchor,
        color: [...member.color, 255],
        entityId: member.entityId,
        contextRows: member.contextRows,
      });
    });
    if (group.members.length > SPIDERFY_MAX_LEGS) {
      const [dx, dy] = offsets[SPIDERFY_MAX_LEGS] ?? [0, 0];
      overflow.push({
        position: [
          group.anchor[0] + dx * lonPerPx,
          group.anchor[1] + dy * latPerPx,
          height,
        ],
        hidden: group.members.length - SPIDERFY_MAX_LEGS,
      });
    }
  }
  if (proxies.length === 0) return [];
  const dark = theme === "dark";
  const legColor: [number, number, number, number] = dark
    ? [255, 255, 255, 130]
    : [30, 30, 30, 130];
  const layers = [
    new LineLayer<SpiderfyDatum>({
      id: `geo-spiderfy-legs-${idSuffix}`,
      data: proxies,
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getSourcePosition: (d) => d.anchor,
      getTargetPosition: (d) => d.position,
      getColor: legColor,
      getWidth: 1.5,
      widthUnits: "pixels",
      parameters: GEO_OVERLAY_PARAMETERS,
      pickable: false,
    }),
    // The hub: the members' own marks are suppressed while fanned, so this
    // small dot is what marks the true shared location the legs meet at.
    new ScatterplotLayer<GroundedSpiderfyGroup>({
      id: `geo-spiderfy-anchors-${idSuffix}`,
      data: groups,
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getPosition: (group) => group.anchor,
      getFillColor: legColor,
      getRadius: ANCHOR_HUB_RADIUS_PX,
      radiusUnits: "pixels",
      stroked: false,
      billboard: true,
      parameters: GEO_OVERLAY_PARAMETERS,
      filled: true,
      pickable: false,
    }),
    new ScatterplotLayer<SpiderfyDatum>({
      id: `geo-spiderfy-proxies-${idSuffix}`,
      data: proxies,
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getPosition: (d) => d.position,
      getFillColor: (d) => d.color,
      getRadius: PROXY_RADIUS_PX,
      radiusUnits: "pixels",
      stroked: true,
      getLineColor: dark ? [248, 250, 252, 235] : [255, 255, 255, 245],
      getLineWidth: (d) =>
        d.entityId === selectedEntityId
          ? PROXY_SELECTED_STROKE_PX
          : PROXY_STROKE_PX,
      updateTriggers: { getLineWidth: selectedEntityId },
      lineWidthUnits: "pixels",
      billboard: true,
      parameters: GEO_OVERLAY_PARAMETERS,
      filled: true,
      pickable: true,
      onClick: onSelectMember
        ? (info) => {
            const datum = info.object as SpiderfyDatum | undefined;
            if (datum) onSelectMember(datum);
          }
        : undefined,
    }),
  ];
  const actionableProxies = proxies.filter((proxy) => actionableEntityIds?.has(proxy.entityId));
  if (actionableProxies.length > 0) {
    layers.push(
      new ScatterplotLayer<SpiderfyDatum>({
        id: `geo-spiderfy-actions-${idSuffix}`,
        data: actionableProxies,
        coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
        getPosition: (datum) => datum.position,
        getRadius: PROXY_RADIUS_PX + 4,
        getLineColor: GEO_ACTION_RING_COLOR,
        getLineWidth: 3,
        radiusUnits: "pixels",
        lineWidthUnits: "pixels",
        billboard: true,
        stroked: true,
        filled: false,
        parameters: GEO_OVERLAY_PARAMETERS,
        pickable: Boolean(onSelectMember),
        onClick: ({ object }) => {
          if (object) onSelectMember?.({
            entityId: object.entityId,
            contextRows: object.contextRows,
          });
        },
      }),
    );
  }
  if (overflow.length > 0) {
    layers.push(
      new TextLayer<SpiderfyOverflowDatum>({
        id: `geo-spiderfy-overflow-${idSuffix}`,
        data: overflow,
        coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
        getPosition: (d) => d.position,
        getText: (d) => `+${d.hidden}`,
        getSize: 12,
        getColor: dark ? [255, 255, 255, 230] : [20, 20, 20, 230],
        parameters: GEO_OVERLAY_PARAMETERS,
        billboard: true,
        pickable: false,
      }) as never,
    );
  }
  return layers;
}
