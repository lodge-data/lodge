import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { ScatterplotLayer } from "@deck.gl/layers";
import { useEffect, useMemo, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import { apiReadScope } from "@/api/readScope";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { GEO_ACTION_RING_COLOR } from "./geoActionStyle";
import { geoAlertRadiusPx } from "./geoAlertLayers";
import type { GeoScene } from "./geoScene";
import { geoObjectStateKey } from "./useGeoObjectStates";
import { sameIdSet } from "./geoScene";

export const GEO_ACTION_RING_KNOWN_LAYER_ID = "network-geo-actions-known";
export const GEO_ACTION_RING_UNKNOWN_LAYER_ID = "network-geo-actions-unknown";

interface GeoObjectStateResponse {
  /** No actions are possible for this caller anywhere in the current project scope. */
  project_actions_unavailable?: boolean;
  actionable_entity_ids?: string[];
  action_target_entity_ids?: Record<string, string>;
}

/** UUID batches remain below the governed app bridge's 128 KiB body limit. */
async function readActionTargets(
  projectId: string,
  entityIds: readonly string[],
  scope: number,
  signal: AbortSignal,
): Promise<GeoObjectStateResponse> {
  const batchSize = 2048;
  const replies: GeoObjectStateResponse[] = [];
  let cursor = 0;
  let failed = false;
  const initialCount = Math.min(2, Math.ceil(entityIds.length / batchSize));
  let initialReplies = 0;
  let decideInitial!: (empty: boolean) => void;
  const initialDecision = new Promise<boolean>(resolve => { decideInitial = resolve; });
  async function worker() {
    try {
      while (!failed && cursor < entityIds.length) {
        signal.throwIfAborted();
        if (apiReadScope() !== scope) throw new DOMException("Read scope changed", "AbortError");
        const start = cursor;
        cursor += batchSize;
        replies[start / batchSize] = await apiFetch<GeoObjectStateResponse>("/network/geo/object-states?actions_only=true", {
          method: "POST",
          signal,
          body: JSON.stringify({ project_id: projectId, entity_ids: entityIds.slice(start, start + batchSize) }),
        });
        if (start < initialCount * batchSize) {
          initialReplies += 1;
          // A normal reply releases both workers immediately. Stop the remaining
          // batches only when every initial reply proves the whole scope empty.
          const reply = replies[start / batchSize];
          const scopeEmpty = reply.project_actions_unavailable === true
            && (reply.actionable_entity_ids?.length ?? 0) === 0
            && Object.keys(reply.action_target_entity_ids ?? {}).length === 0;
          if (!scopeEmpty) decideInitial(false);
          else if (initialReplies === initialCount) decideInitial(true);
          if (await initialDecision) return;
        }
      }
    } catch (error) {
      failed = true;
      decideInitial(false);
      throw error;
    }
  }
  await Promise.all(Array.from({ length: Math.min(2, Math.ceil(entityIds.length / batchSize)) }, worker));
  const actionable = new Set<string>();
  const targets = new Map<string, string>();
  for (const reply of replies) {
    for (const id of reply.actionable_entity_ids ?? []) actionable.add(id);
    for (const [anchor, target] of Object.entries(reply.action_target_entity_ids ?? {})) targets.set(anchor, target);
  }
  return { actionable_entity_ids: [...actionable], action_target_entity_ids: Object.fromEntries(targets) };
}

interface ActionPoint {
  entityId: string;
  selectEntityId?: string;
  position: [number, number, number];
  elevationKnown?: boolean;
}

const EMPTY_ACTIONABLE_IDS: ReadonlySet<string> = new Set();

export function mergeCheckedActionableIds(
  previous: ReadonlySet<string>,
  requested: readonly string[],
  actionable: readonly string[],
): ReadonlySet<string> {
  const next = new Set(previous);
  for (const entityId of requested) next.delete(entityId);
  for (const entityId of actionable) next.add(entityId);
  return next;
}

export function buildGeoActionRingPoints(
  scene: GeoScene,
  actionableIds: ReadonlySet<string>,
  drawsEntities: boolean,
  singletonIndices: ReadonlySet<number>,
  suppressedIds: ReadonlySet<string>,
  actionTargetEntityIds?: ReadonlyMap<string, string>,
): { known: ActionPoint[]; unknown: ActionPoint[] } {
  const known: ActionPoint[] = [];
  const unknown: ActionPoint[] = [];
  for (const entityId of actionableIds) {
    const index = scene.getNodeIndexById(entityId);
    if (
      index === undefined ||
      suppressedIds.has(entityId) ||
      (scene.nodeRadii[index] ?? 0) <= 0 ||
      !((drawsEntities && (scene.nodeMarkRadii[index] ?? 0) > 0) || singletonIndices.has(index))
    ) continue;
    const point: ActionPoint = {
      entityId,
      ...(actionTargetEntityIds?.has(entityId)
        ? { selectEntityId: actionTargetEntityIds.get(entityId) }
        : {}),
      position: [
        scene.nodePositions[index * 3],
        scene.nodePositions[index * 3 + 1],
        scene.nodePositions[index * 3 + 2],
      ],
      elevationKnown: scene.nodeElevationKnown[index] === 1,
    };
    (point.elevationKnown ? known : unknown).push(point);
  }
  return { known, unknown };
}

function actionRingLayer(
  id: string,
  points: readonly ActionPoint[],
  radiusPx: number,
  modelMatrix: readonly number[],
  onSelectNode?: (entityId: string) => void,
) {
  if (points.length === 0) return null;
  return new ScatterplotLayer<ActionPoint>({
    id,
    data: points,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    modelMatrix: modelMatrix as never,
    getPosition: (point) => point.position,
    getRadius: radiusPx,
    getLineColor: GEO_ACTION_RING_COLOR,
    getLineWidth: 3,
    radiusUnits: "pixels",
    lineWidthUnits: "pixels",
    billboard: true,
    stroked: true,
    filled: false,
    pickable: Boolean(onSelectNode),
    onClick: ({ object }) => {
      if (object) onSelectNode?.(object.selectEntityId ?? object.entityId);
    },
    parameters: GEO_OVERLAY_PARAMETERS,
  });
}

/** Live objects that accept at least one operation in their current state. */
export function useGeoActionableEntityIds({
  projectId,
  graph,
  live,
  refreshToken,
}: {
  projectId: string;
  graph: PackedNetworkBinaryGraph | null;
  live: boolean;
  refreshToken: number;
}): {
  entityIds: ReadonlySet<string>;
  targetEntityIds: ReadonlyMap<string, string>;
} {
  const entityIds = useMemo(() => {
    if (!live || !graph) return [];
    return Array.from({ length: graph.nodeCount }, (_, index) =>
      graph.nodeIdAt(index),
    );
  }, [graph, live]);
  const readScope = apiReadScope();
  const requestScope = `${projectId}:${live}:${readScope}`;
  const controllers = useRef(new Set<AbortController>()).current;
  useEffect(() => () => {
    for (const controller of controllers) controller.abort();
  }, [controllers, requestScope]);
  const [settled, setSettled] = useState<{
    scope: string;
    ids: ReadonlySet<string>;
    targets: ReadonlyMap<string, string>;
  } | null>(null);
  const retainedIds =
    settled?.scope === requestScope ? settled.ids : EMPTY_ACTIONABLE_IDS;
  const requestedEntityIds = useMemo(
    () => {
      const visible = new Set(entityIds);
      const additional = [...retainedIds].filter(id => !visible.has(id));
      return additional.length ? [...entityIds, ...additional] : entityIds;
    },
    [entityIds, retainedIds],
  );
  const retainedRequestKey = `${geoObjectStateKey(
    projectId,
    requestedEntityIds,
  )}:${refreshToken}`;

  useEffect(() => {
    if (!live || requestedEntityIds.length === 0) return;
    const controller = new AbortController();
    controllers.add(controller);
    const isCurrent = () => !controller.signal.aborted && apiReadScope() === readScope;
    const clearPreviousScope = () => {
      setSettled(previous => previous?.scope === requestScope ? null : previous);
    };
    void readActionTargets(projectId, requestedEntityIds, readScope, controller.signal)
      .then((response) => {
        if (!isCurrent()) {
          if (apiReadScope() !== readScope) clearPreviousScope();
          return;
        }
        const actionableIds = response.actionable_entity_ids ?? [];
        setSettled((previous) => {
          const nextIds = mergeCheckedActionableIds(
            previous?.scope === requestScope
              ? previous.ids
              : EMPTY_ACTIONABLE_IDS,
            requestedEntityIds,
            actionableIds,
          );
          const nextTargets = new Map(
            previous?.scope === requestScope ? previous.targets : [],
          );
          for (const entityId of requestedEntityIds) nextTargets.delete(entityId);
          for (const [anchorId, targetId] of Object.entries(
            response.action_target_entity_ids ?? {},
          )) {
            nextTargets.set(anchorId, targetId);
          }
          // A completed response is authoritative for the IDs it checked,
          // while IDs from another in-flight viewport remain intact. This is
          // what makes a fast full-projection -> viewport transition safe.
          return previous?.scope === requestScope &&
            sameIdSet(previous.ids, nextIds) &&
            previous.targets.size === nextTargets.size &&
            [...previous.targets].every(
              ([anchorId, targetId]) => nextTargets.get(anchorId) === targetId,
            )
            ? previous
            : { scope: requestScope, ids: nextIds, targets: nextTargets };
        });
      })
      .catch((error: unknown) => {
        if (!isCurrent()) {
          if (apiReadScope() !== readScope) clearPreviousScope();
          return;
        }
        controller.abort();
        // Publish only complete reads; preserve the last verified answer on failure.
        console.error("Failed to refresh geographic action targets", error);
      }).finally(() => controllers.delete(controller));
    // Overlapping viewports can discover offscreen targets; let their checked
    // answers finish within this scope. Scope changes and unmount abort all reads.
  }, [live, projectId, requestedEntityIds, requestScope, retainedRequestKey, readScope, controllers]);

  // Keep the last policy-checked answer visible while viewport streaming
  // replaces the packed graph and the next sidecar request is in flight. The
  // retained IDs are included in that next request, so policy and operation
  // state are rechecked instead of being trusted indefinitely.
  if (!live || settled?.scope !== requestScope) {
    return { entityIds: EMPTY_ACTIONABLE_IDS, targetEntityIds: new Map() };
  }
  return { entityIds: settled.ids, targetEntityIds: settled.targets };
}

/** Orange rings for objects that accept at least one operation right now. */
export function useGeoActionRings({
  scene,
  live,
  zoom,
  knownModelMatrix,
  unknownModelMatrix,
  actionableEntityIds,
  actionTargetEntityIds,
  drawsEntities,
  clustersVisible,
  clusterSingletonIndices,
  spiderfiedEntityIds,
  positionedEntityIds,
  onSelectNode,
}: {
  scene: GeoScene | null;
  live: boolean;
  zoom: number;
  knownModelMatrix: readonly number[];
  unknownModelMatrix: readonly number[];
  actionableEntityIds: ReadonlySet<string>;
  actionTargetEntityIds?: ReadonlyMap<string, string>;
  drawsEntities: boolean;
  clustersVisible: boolean;
  clusterSingletonIndices: readonly number[];
  spiderfiedEntityIds: ReadonlySet<string>;
  positionedEntityIds: ReadonlySet<string>;
  onSelectNode?: (entityId: string) => void;
}) {
  return useMemo(() => {
    if (!live || !scene) return [];
    const { known, unknown } = buildGeoActionRingPoints(
      scene, actionableEntityIds, drawsEntities,
      new Set(clustersVisible ? clusterSingletonIndices : []),
      new Set([...spiderfiedEntityIds, ...positionedEntityIds]),
      actionTargetEntityIds,
    );
    const radiusPx = geoAlertRadiusPx(zoom) + 4;
    return [
      actionRingLayer(
        GEO_ACTION_RING_KNOWN_LAYER_ID,
        known,
        radiusPx,
        knownModelMatrix,
        onSelectNode,
      ),
      actionRingLayer(
        GEO_ACTION_RING_UNKNOWN_LAYER_ID,
        unknown,
        radiusPx,
        unknownModelMatrix,
        onSelectNode,
      ),
    ].filter((layer) => layer !== null);
  }, [
    knownModelMatrix,
    live,
    onSelectNode,
    actionableEntityIds,
    actionTargetEntityIds,
    clusterSingletonIndices,
    clustersVisible,
    drawsEntities,
    positionedEntityIds,
    scene,
    spiderfiedEntityIds,
    unknownModelMatrix,
    zoom,
  ]);
}
