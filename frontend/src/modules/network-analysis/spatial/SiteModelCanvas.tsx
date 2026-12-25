import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { TransformControls } from "three/addons/controls/TransformControls.js";
import { apiFetch, apiFetchArrayBuffer } from "@/api/client";
import {
  isSpatialPlacementVisible,
  spatialObjectSetKey,
} from "./spatialPlacements";
import type {
  SiteModelCanvasProps,
  SpatialTrajectoryGroup,
} from "./spatialCanvasTypes";
import type { SpatialOutcomeTrajectory } from "./spatialOutcome";
import {
  applyPlacement,
  createSpatialThreeEnvironment,
  disposeObject,
  fitCamera,
  loadGlb,
  prepareMesh,
  resolveContentPath,
  spatialViewerError,
  visibleWorldBounds,
} from "./spatialThreeScene";
import {
  clearSpatialWorldContents,
  populateSpatialWorld,
  type SpatialWorldContents,
} from "./spatialWorldContents";
import { batchStaticMeshes } from "./spatialMeshBatching";
import { bindSpatialPicking } from "./spatialPicking";
import { createSpatialTransformControls } from "./spatialTransformControls";
import { replaceCoverageObject } from "./spatialCoverageScene";
import { createSpatialRenderLoop } from "./spatialRenderLoop";
import { SpatialCanvasSurface } from "./SpatialCanvasSurface";
import { useLatestSpatialValue } from "./useLatestSpatialValue";
import { useSpatialVisualSceneState } from "./useSpatialVisualSceneState";
import { defineSourceText } from "@/lib/i18n";
import {
  isEmbeddedSpatialEntity,
  registerEmbeddedSpatialEntities,
} from "./spatialEmbeddedEntities";
import {
  applySpatialDependencyScene,
  spatialDependencyLinks,
} from "./spatialDependencies";
const EMPTY_TRAJECTORIES: readonly SpatialOutcomeTrajectory[] = [];
const EMPTY_TRAJECTORY_GROUPS: readonly SpatialTrajectoryGroup[] = [];
const EMPTY_RELATIONSHIPS = [] as const;
/** Ontology-native spatial renderer. Isaac may update poses, but never owns this scene. */
export function SiteModelCanvas({
  model,
  placements = [],
  comparison = null,
  coverage = null,
  trajectories = EMPTY_TRAJECTORIES,
  trajectoryGroups = EMPTY_TRAJECTORY_GROUPS,
  visualState = null,
  selectedEntityId = null,
  selectedRelationships = EMPTY_RELATIONSHIPS,
  onSelectEntity,
  displayMode = "overlay",
  editable = false,
  editTool = "translate",
  cameraState = null,
  fitViewRequest = 0,
  onCameraChange,
  onEditStart,
  onEditPlacement,
  onEditCommit,
}: SiteModelCanvasProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const onSelectRef = useLatestSpatialValue(onSelectEntity);
  const entityObjectsRef = useRef(new Map<string, THREE.Object3D>());
  const placementsRef = useLatestSpatialValue(placements);
  const comparisonRef = useLatestSpatialValue(comparison);
  const selectedEntityIdRef = useLatestSpatialValue(selectedEntityId);
  const facilityRef = useRef<THREE.Object3D | null>(null);
  const worldRef = useRef<THREE.Group | null>(null);
  const coverageProjectionRef = useRef(coverage);
  const coverageObjectRef = useRef<THREE.Group | null>(null);
  const displayModeRef = useLatestSpatialValue(displayMode);
  const editableRef = useLatestSpatialValue(editable);
  const editToolRef = useLatestSpatialValue(editTool);
  const onEditPlacementRef = useLatestSpatialValue(onEditPlacement);
  const onCameraChangeRef = useLatestSpatialValue(onCameraChange);
  const onEditStartRef = useLatestSpatialValue(onEditStart);
  const onEditCommitRef = useLatestSpatialValue(onEditCommit);
  const cameraStateRef = useLatestSpatialValue(cameraState);
  const transformRef = useRef<TransformControls | null>(null);
  const cameraWasChangedRef = useRef(false);
  const trajectoriesRef = useLatestSpatialValue(trajectories);
  const trajectoryGroupsRef = useLatestSpatialValue(trajectoryGroups);
  const contentsRef = useRef<SpatialWorldContents | null>(null);
  /**
   * Published once the renderer and its facility asset are built. The placement
   * effect depends on this handle, so "the scene exists first" is a data
   * dependency rather than an ordering convention.
   */
  const [stage, setStage] = useState<{
    world: THREE.Group;
    camera: THREE.PerspectiveCamera;
    controls: OrbitControls;
    captureCamera: () => void;
  } | null>(null);
  const fitViewRef = useRef<(() => void) | null>(null);
  const invalidateRef = useRef<((shadows?: boolean) => void) | null>(null);
  const [result, setResult] = useState<{
    modelId: string;
    status: "ready" | "failed";
    problem: string | null;
  } | null>(null);
  const trajectorySetKey = useMemo(
    () => JSON.stringify([trajectories, trajectoryGroups]),
    [trajectories, trajectoryGroups],
  );
  const objectSetKey = useMemo(
    () =>
      `${spatialObjectSetKey(placements, comparison?.baseline ?? [])}:${trajectorySetKey}`,
    [comparison?.baseline, placements, trajectorySetKey],
  );
  const dependencyLinks = useMemo(
    () =>
      spatialDependencyLinks(
        selectedEntityId,
        placements,
        selectedRelationships,
      ),
    [placements, selectedEntityId, selectedRelationships],
  );
  const dependencyLinksRef = useRef(dependencyLinks);
  dependencyLinksRef.current = dependencyLinks;
  useEffect(() => {
    if (fitViewRequest > 0) fitViewRef.current?.();
  }, [fitViewRequest]);
  useEffect(() => {
    coverageProjectionRef.current = coverage;
    const world = worldRef.current;
    if (!world) return;
    coverageObjectRef.current = replaceCoverageObject(
      world,
      coverageObjectRef.current,
      coverage,
    );
    invalidateRef.current?.(true);
  }, [coverage]);

  const {
    applyCurrent: applyCurrentVisualState,
    clear: clearVisualState,
    mismatchCount: replayMismatchCount,
  } = useSpatialVisualSceneState({
    worldRef,
    entityObjectsRef,
    visualState,
  });
  useEffect(() => {
    const transform = transformRef.current;
    if (!transform) return;
    transform.setMode(editTool);
    transform.setSpace(editTool === "translate" ? "world" : "local");
    const selected = selectedEntityId
      ? entityObjectsRef.current.get(selectedEntityId)
      : null;
    if (
      editable &&
      selected &&
      selected !== facilityRef.current &&
      !isEmbeddedSpatialEntity(selected)
    )
      transform.attach(selected);
    else transform.detach();
    invalidateRef.current?.();
  }, [editable, editableRef, editTool, selectedEntityId]);

  useEffect(() => {
    const placementsByEntity = new Map(
      placements.map((placement) => [placement.entity_id, placement]),
    );
    entityObjectsRef.current.forEach((object, entityId) => {
      const placement = placementsByEntity.get(entityId);
      if (placement) applyPlacement(object, placement);
    });
    applySpatialDependencyScene(
      entityObjectsRef.current,
      worldRef.current,
      selectedEntityId,
      dependencyLinks,
    );
    invalidateRef.current?.(true);
    const transform = transformRef.current;
    const selected = selectedEntityId
      ? entityObjectsRef.current.get(selectedEntityId)
      : null;
    if (
      transform &&
      editableRef.current &&
      selected &&
      selected !== facilityRef.current
    ) {
      transform.attach(selected);
    } else transform?.detach();
  }, [comparison, dependencyLinks, editableRef, placements, selectedEntityId]);

  useEffect(() => {
    if (facilityRef.current)
      facilityRef.current.visible = displayMode !== "reconstruction";
    const placementsByEntity = new Map(
      placements.map((placement) => [placement.entity_id, placement]),
    );
    entityObjectsRef.current.forEach((object, entityId) => {
      if (
        entityId !== model?.facility_entity_id &&
        !isEmbeddedSpatialEntity(object)
      ) {
        const placement = placementsByEntity.get(entityId);
        object.visible = isSpatialPlacementVisible(displayMode, placement);
      }
    });
    invalidateRef.current?.(true);
  }, [displayMode, model?.facility_entity_id, placements]);

  useEffect(() => {
    invalidateRef.current?.();
  }, [visualState]);

  // The renderer, its controls and the facility asset outlive any one
  // placement set. Keeping them in their own effect is what stops a placement
  // arriving from tearing the scene down and re-fetching a facility GLB that
  // can run to tens of megabytes.
  useEffect(() => {
    const host = hostRef.current;
    if (!host || !model?.root_url) return;
    const abort = new AbortController();
    // Captured here so teardown clears the map this effect actually populated.
    const entityObjects = entityObjectsRef.current;
    const { camera, environment, pmrem, renderer, scene } =
      createSpatialThreeEnvironment(host);

    const world = new THREE.Group();
    scene.add(world);
    worldRef.current = world;
    coverageObjectRef.current = replaceCoverageObject(
      world,
      null,
      coverageProjectionRef.current,
    );
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.07;
    controls.screenSpacePanning = true;
    controls.mouseButtons.LEFT = THREE.MOUSE.ROTATE;
    controls.mouseButtons.MIDDLE = THREE.MOUSE.PAN;
    controls.mouseButtons.RIGHT = THREE.MOUSE.PAN;
    controls.minDistance = 0.05;
    controls.maxDistance = 500;
    cameraWasChangedRef.current = false;
    const captureCamera = () =>
      onCameraChangeRef.current?.({
        position: camera.position.toArray() as [number, number, number],
        target: controls.target.toArray() as [number, number, number],
      });
    fitViewRef.current = () => {
      if (fitCamera(camera, controls, visibleWorldBounds(world))) {
        captureCamera();
      }
    };
    const captureChangedCamera = () => {
      cameraWasChangedRef.current = true;
      captureCamera();
    };
    controls.addEventListener("end", captureChangedCamera);
    const transform = createSpatialTransformControls({
      camera,
      domElement: renderer.domElement,
      controls,
      editTool: editToolRef.current,
      onEditStart: () => onEditStartRef.current?.(),
      onEditCommit: () => onEditCommitRef.current?.(),
      onEditPlacement: (entityId, edit) =>
        onEditPlacementRef.current?.(entityId, edit),
      invalidate: (shadows) => invalidateRef.current?.(shadows),
    });
    scene.add(transform.getHelper());
    transformRef.current = transform;

    let disposed = false;
    const resize = () => {
      const width = Math.max(host.clientWidth, 1);
      const height = Math.max(host.clientHeight, 1);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      invalidateRef.current?.();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(host);
    resize();
    const renderLoop = createSpatialRenderLoop({
      requestFrame: window.requestAnimationFrame.bind(window),
      cancelFrame: window.cancelAnimationFrame.bind(window),
      update: () => controls.update(),
      render: () => renderer.render(scene, camera),
      requestShadowUpdate: () => {
        renderer.shadowMap.needsUpdate = true;
      },
    });
    invalidateRef.current = renderLoop.invalidate;
    const invalidateRender = () => renderLoop.invalidate();
    controls.addEventListener("change", invalidateRender);
    transform.addEventListener("change", invalidateRender);
    renderLoop.invalidate(true);

    const unbindPicking = bindSpatialPicking({
      camera,
      renderer,
      world,
      facilityEntityId: model.facility_entity_id,
      onSelect: (entityId, anchor) => onSelectRef.current?.(entityId, anchor),
    });

    void (async () => {
      try {
        setResult(null);
        {
          const tileset = await apiFetch<{
            root?: { content?: { uri?: string; url?: string } };
          }>(model.root_url!, { signal: abort.signal });
          const contentUri =
            tileset.root?.content?.uri ?? tileset.root?.content?.url;
          if (!contentUri || !/\.glb$/i.test(contentUri)) {
            throw new Error(
              defineSourceText(
                "This scene requires a self-contained GLB root asset.",
              ),
            );
          }
          const facility = await loadGlb(
            await apiFetchArrayBuffer(
              resolveContentPath(model.root_url!, contentUri),
              { signal: abort.signal },
            ),
          );
          if (disposed) return;
          batchStaticMeshes(facility);
          prepareMesh(
            facility,
            model.facility_entity_id,
            selectedEntityIdRef.current === model.facility_entity_id,
          );
          world.add(facility);
          facilityRef.current = facility;
          facility.visible = displayModeRef.current !== "reconstruction";
          // Registered once: a placement change must not re-walk a 35,000-node
          // assembly to rediscover entities that did not move.
          registerEmbeddedSpatialEntities(
            entityObjects,
            facility,
            model.facility_entity_id,
          );
        }
        if (abort.signal.aborted) return;
        setStage({ world, camera, controls, captureCamera });
      } catch (error) {
        if (!abort.signal.aborted)
          setResult({
            modelId: model.id,
            status: "failed",
            problem: spatialViewerError(error),
          });
      }
    })();

    return () => {
      disposed = true;
      abort.abort();
      renderLoop.dispose();
      observer.disconnect();
      unbindPicking();
      controls.removeEventListener("end", captureChangedCamera);
      controls.removeEventListener("change", invalidateRender);
      transform.removeEventListener("change", invalidateRender);
      controls.dispose();
      transform.detach();
      transform.dispose();
      transformRef.current = null;
      fitViewRef.current = null;
      invalidateRef.current = null;
      contentsRef.current = null;
      setStage(null);
      entityObjects.clear();
      facilityRef.current = null;
      worldRef.current = null;
      coverageObjectRef.current = null;
      clearVisualState();
      disposeObject(scene);
      environment.dispose();
      pmrem.dispose();
      renderer.dispose();
      host.replaceChildren();
    };
  }, [
    clearVisualState,
    coverageProjectionRef,
    displayModeRef,
    editToolRef,
    model,
    onCameraChangeRef,
    onEditCommitRef,
    onEditPlacementRef,
    onEditStartRef,
    onSelectRef,
    selectedEntityIdRef,
  ]);

  // Only the placement set. This is the effect a new placement, comparison or
  // trajectory re-runs, and it never touches the renderer or the facility.
  useEffect(() => {
    if (!model || !stage) return;
    const { world, camera, controls, captureCamera } = stage;
    const entityObjects = entityObjectsRef.current;
    const abort = new AbortController();
    clearSpatialWorldContents(world, entityObjects, contentsRef.current);
    contentsRef.current = null;
    void (async () => {
      try {
        const contents = await populateSpatialWorld({
          world,
          camera,
          controls,
          entityObjects,
          facility: facilityRef.current,
          placements: placementsRef.current,
          comparison: comparisonRef.current,
          displayMode: displayModeRef.current,
          selectedEntityId: selectedEntityIdRef.current,
          dependencyLinks: dependencyLinksRef.current,
          trajectories: trajectoriesRef.current,
          trajectoryGroups: trajectoryGroupsRef.current,
          restoredCamera: cameraStateRef.current,
          cameraWasChanged: () => cameraWasChangedRef.current,
          signal: abort.signal,
          fetchBytes: (url, signal) => apiFetchArrayBuffer(url, { signal }),
          invalidate: (shadows) => invalidateRef.current?.(shadows),
          captureCamera,
          applyVisualState: applyCurrentVisualState,
          attachTransform: (selected) => {
            const transform = transformRef.current;
            if (
              transform &&
              editableRef.current &&
              selected &&
              selected !== facilityRef.current &&
              !isEmbeddedSpatialEntity(selected)
            )
              transform.attach(selected);
            else transform?.detach();
          },
        });
        if (abort.signal.aborted) {
          clearSpatialWorldContents(world, entityObjects, contents);
          return;
        }
        contentsRef.current = contents;
        setResult({ modelId: model.id, status: "ready", problem: null });
      } catch (error) {
        if (!abort.signal.aborted)
          setResult({
            modelId: model.id,
            status: "failed",
            problem: spatialViewerError(error),
          });
      }
    })();
    return () => abort.abort();
  }, [
    applyCurrentVisualState,
    cameraStateRef,
    comparisonRef,
    dependencyLinksRef,
    displayModeRef,
    editableRef,
    model,
    objectSetKey,
    placementsRef,
    selectedEntityIdRef,
    stage,
    trajectoriesRef,
    trajectoryGroupsRef,
  ]);

  const current = model && result?.modelId === model.id ? result : null;
  return (
    <SpatialCanvasSurface hostRef={hostRef} loading={Boolean(model && !current)}
      problem={current?.status === "failed" ? current.problem : null}
      replayMismatchCount={replayMismatchCount} />
  );
}
