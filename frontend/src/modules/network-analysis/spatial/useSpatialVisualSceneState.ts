import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import * as THREE from "three";

import type { SpatialVisualState } from "./spatialVisualOutcome";
import {
  applyArticulatedVisualState,
  replaceSpatialVisualOverlay,
} from "./spatialVisualScene";

export function useSpatialVisualSceneState({
  worldRef,
  entityObjectsRef,
  visualState,
}: {
  worldRef: RefObject<THREE.Group | null>;
  entityObjectsRef: RefObject<Map<string, THREE.Object3D>>;
  visualState: SpatialVisualState | null;
}) {
  const overlayRef = useRef<THREE.Group | null>(null);
  const stateRef = useRef(visualState);
  const [mismatchCount, setMismatchCount] = useState(0);

  const applyCurrent = useCallback(
    (
      world: THREE.Group,
      entityObjects: ReadonlyMap<string, THREE.Object3D>,
    ) => {
      const unresolved = applyArticulatedVisualState(
        entityObjects,
        stateRef.current,
      );
      setMismatchCount(unresolved.length);
      overlayRef.current = replaceSpatialVisualOverlay(
        world,
        overlayRef.current,
        stateRef.current,
      );
    },
    [],
  );

  const clear = useCallback(() => {
    overlayRef.current = null;
    setMismatchCount(0);
  }, []);

  useEffect(() => {
    stateRef.current = visualState;
    if (worldRef.current)
      applyCurrent(worldRef.current, entityObjectsRef.current);
  }, [applyCurrent, entityObjectsRef, visualState, worldRef]);

  return { applyCurrent, clear, mismatchCount };
}
