import * as THREE from "three";
import type { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

import { defineSourceText } from "@/lib/i18n";
import {
  isSpatialPlacementProvisional,
  type SpatialEntityPlacement,
} from "./spatialPlacements";
import type { SpatialOutcomeTrajectory } from "./spatialOutcome";
import { prepareSpatialEntityIdentity } from "./spatialEmbeddedEntities";

export const SELECTED_COLOR = new THREE.Color("#facc15");
const DEFAULT_COLOR = new THREE.Color("#38bdf8");
const PROVISIONAL_COLOR = new THREE.Color("#f59e0b");

export function createSpatialThreeEnvironment(host: HTMLDivElement) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color("#09111d");
  scene.fog = new THREE.FogExp2("#09111d", 0.012);
  const camera = new THREE.PerspectiveCamera(42, 1, 0.01, 1000);
  camera.up.set(0, 0, 1);
  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    powerPreference: "high-performance",
  });
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.shadowMap.autoUpdate = false;
  renderer.shadowMap.needsUpdate = true;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75));
  renderer.domElement.style.cssText = "display:block;width:100%;height:100%";
  host.replaceChildren(renderer.domElement);

  const pmrem = new THREE.PMREMGenerator(renderer);
  const environment = pmrem.fromScene(new RoomEnvironment());
  scene.environment = environment.texture;
  const key = new THREE.DirectionalLight("#fff5df", 3.2);
  key.position.set(6, -8, 12);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  key.shadow.camera.far = 60;
  scene.add(key, new THREE.HemisphereLight("#b9ddff", "#18202d", 1.25));

  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(100, 100),
    new THREE.MeshStandardMaterial({
      color: "#101b2a",
      roughness: 0.72,
      metalness: 0.08,
    }),
  );
  ground.receiveShadow = true;
  ground.position.z = -0.012;
  scene.add(ground);
  const grid = new THREE.GridHelper(100, 100, "#31506d", "#203349");
  grid.rotation.x = Math.PI / 2;
  grid.position.z = -0.006;
  grid.material.opacity = 0.42;
  grid.material.transparent = true;
  scene.add(grid);
  return { camera, environment, pmrem, renderer, scene };
}

export function resolveContentPath(
  rootUrl: string,
  contentUri: string,
): string {
  if (
    !rootUrl.startsWith("/") ||
    contentUri.startsWith("/") ||
    contentUri.includes("\\") ||
    contentUri.includes("?") ||
    contentUri.includes("#") ||
    /^[a-z][a-z\d+.-]*:/i.test(contentUri)
  ) {
    throw new Error(
      defineSourceText("The model references an invalid archive asset."),
    );
  }
  const segments = contentUri.split("/").filter((segment) => segment !== ".");
  if (segments.some((segment) => !segment || segment === "..")) {
    throw new Error(
      defineSourceText("The model references an invalid archive asset."),
    );
  }
  return `${rootUrl.slice(0, rootUrl.lastIndexOf("/") + 1)}${segments.join("/")}`;
}

export function spatialViewerError(error: unknown): string {
  return error instanceof Error
    ? error.message
    : defineSourceText("The 3D model could not be loaded.");
}

export function loadGlb(bytes: ArrayBuffer): Promise<THREE.Group> {
  return new Promise((resolve, reject) => {
    new GLTFLoader().parse(
      bytes,
      "",
      (gltf) => {
        // glTF is Y-up by specification; Lodge's local metric world and Isaac
        // are Z-up. Keep placement transforms on an outer entity root and
        // convert only the governed visual payload. The marker lets
        // articulated replay resolve the manifest against the original scene
        // hierarchy and transform root-relative Isaac poses into that basis.
        const entityRoot = new THREE.Group();
        gltf.scene.rotation.x = Math.PI / 2;
        gltf.scene.userData.lodgeGltfContentRoot = true;
        entityRoot.add(gltf.scene);
        resolve(entityRoot);
      },
      reject,
    );
  });
}

export function disposeObject(root: THREE.Object3D) {
  root.traverse((object) => {
    if (
      !(object instanceof THREE.Mesh) &&
      !(object instanceof THREE.Points) &&
      !(object instanceof THREE.LineSegments) &&
      !(object instanceof THREE.Line)
    )
      return;
    object.geometry.dispose();
    const materials = Array.isArray(object.material)
      ? object.material
      : [object.material];
    materials.forEach((material) => material.dispose());
  });
}

export function boxObject(placement: SpatialEntityPlacement): THREE.Object3D {
  if (placement.geometry.kind !== "box")
    throw new Error(defineSourceText("Expected box geometry"));
  const dimensions = placement.geometry.dimensions_m;
  const geometry = new THREE.BoxGeometry(...dimensions);
  const roomShell = placement.entity_type.toLowerCase() === "room";
  const provisional = isSpatialPlacementProvisional(placement);
  const color = placement.color ?? DEFAULT_COLOR;
  const mesh = new THREE.Mesh(
    geometry,
    new THREE.MeshStandardMaterial({
      color,
      roughness: 0.46,
      metalness: 0.08,
      transparent: roomShell || provisional,
      opacity: roomShell ? 0.1 : provisional ? 0.58 : 1,
      depthWrite: !roomShell && !provisional,
      side: roomShell ? THREE.DoubleSide : THREE.FrontSide,
    }),
  );
  if (!roomShell && !provisional) {
    mesh.userData.baseDimensions = [...dimensions];
    return mesh;
  }
  const shell = new THREE.Group();
  shell.userData.baseDimensions = [...dimensions];
  shell.add(
    mesh,
    new THREE.LineSegments(
      new THREE.EdgesGeometry(geometry),
      new THREE.LineBasicMaterial({
        color: provisional ? PROVISIONAL_COLOR : color,
        transparent: true,
        opacity: 0.78,
      }),
    ),
  );
  return shell;
}

export function prepareMesh(
  root: THREE.Object3D,
  entityId: string,
  selected: boolean,
  color?: string | null,
  provisional = false,
) {
  prepareSpatialEntityIdentity(root, entityId);
  // A CAD assembly reaches one material shared across tens of thousands of
  // meshes, so the prepared copy is cached rather than cloned per mesh, which
  // would hand the renderer that many distinct materials and defeat batching.
  //
  // The cache is keyed by owning entity as well as source material: dependency
  // emphasis dims a neighbourhood by mutating materials, so two entities that
  // shared one instance could not be emphasized apart.
  const prepared = new Map<string, Map<THREE.Material, THREE.Material>>();
  const prepare = (material: THREE.Material, owner: string): THREE.Material => {
    let byMaterial = prepared.get(owner);
    if (!byMaterial) {
      byMaterial = new Map<THREE.Material, THREE.Material>();
      prepared.set(owner, byMaterial);
    }
    const cached = byMaterial.get(material);
    if (cached) return cached;
    const copy = material.clone();
    if (copy instanceof THREE.MeshStandardMaterial) {
      if (color) copy.color.set(color);
      if (provisional) {
        copy.color.lerp(PROVISIONAL_COLOR, 0.38);
        copy.transparent = true;
        copy.opacity = Math.min(copy.opacity, 0.66);
        copy.depthWrite = false;
      }
      copy.roughness = Math.max(copy.roughness, 0.28);
      copy.envMapIntensity = 0.85;
      if (selected) {
        copy.emissive.copy(SELECTED_COLOR);
        copy.emissiveIntensity = 0.32;
      }
    }
    byMaterial.set(material, copy);
    return copy;
  };
  root.traverse((object) => {
    if (!(object instanceof THREE.Mesh)) return;
    object.castShadow = true;
    object.receiveShadow = true;
    const owner = object.userData.entityId as string;
    object.material = Array.isArray(object.material)
      ? object.material.map((material) => prepare(material, owner))
      : prepare(object.material, owner);
  });
}

export function applyPlacement(
  object: THREE.Object3D,
  placement: SpatialEntityPlacement,
) {
  object.position.set(...placement.position);
  const [roll, pitch, yaw] = placement.orientation_degrees;
  object.rotation.set(
    THREE.MathUtils.degToRad(roll),
    THREE.MathUtils.degToRad(pitch),
    THREE.MathUtils.degToRad(yaw),
    "XYZ",
  );
  if (placement.geometry.kind === "box") {
    const base = object.userData.baseDimensions as
      [number, number, number] | undefined;
    if (base)
      object.scale.set(
        placement.geometry.dimensions_m[0] / base[0],
        placement.geometry.dimensions_m[1] / base[1],
        placement.geometry.dimensions_m[2] / base[2],
      );
  }
}

export function fitCamera(
  camera: THREE.PerspectiveCamera,
  controls: OrbitControls,
  bounds: THREE.Box3,
  direction = new THREE.Vector3(1, -1, 0.8),
) {
  if (bounds.isEmpty()) return false;
  const center = bounds.getCenter(new THREE.Vector3());
  const radius = Math.max(
    bounds.getSize(new THREE.Vector3()).length() * 0.65,
    1.5,
  );
  controls.target.copy(center);
  camera.position.copy(center).add(direction.clone().multiplyScalar(radius));
  camera.near = Math.max(radius / 1000, 0.01);
  camera.far = Math.max(radius * 100, 100);
  camera.updateProjectionMatrix();
  controls.update();
  return true;
}

export function visibleWorldBounds(world: THREE.Group): THREE.Box3 {
  const bounds = new THREE.Box3();
  world.children.forEach((object) => {
    if (object.visible) bounds.expandByObject(object, true);
  });
  return bounds;
}

export function visibleWorldObjects(world: THREE.Group): THREE.Object3D[] {
  return world.children.filter((object) => object.visible);
}

export function trajectoryFocusBounds(
  entityObjects: ReadonlyMap<string, THREE.Object3D>,
  ...trajectorySets: readonly (readonly SpatialOutcomeTrajectory[])[]
): THREE.Box3 {
  const bounds = new THREE.Box3();
  trajectorySets.flat().forEach((trajectory) => {
    const entity = entityObjects.get(trajectory.entity_id);
    if (entity?.visible) bounds.expandByObject(entity, true);
    trajectory.samples.forEach((sample) =>
      bounds.expandByPoint(new THREE.Vector3(...sample.position_m)),
    );
  });
  if (!bounds.isEmpty()) {
    const contextMargin = Math.max(
      2,
      bounds.getSize(new THREE.Vector3()).length() * 0.35,
    );
    bounds.expandByScalar(contextMargin);
  }
  return bounds;
}

export function trajectoryLine(
  trajectory: SpatialOutcomeTrajectory,
  color = "#22d3ee",
): THREE.Line {
  const geometry = new THREE.BufferGeometry().setFromPoints(
    trajectory.samples.map((sample) => new THREE.Vector3(...sample.position_m)),
  );
  const line = new THREE.Line(
    geometry,
    new THREE.LineBasicMaterial({
      color,
      transparent: true,
      opacity: 0.9,
      depthTest: false,
    }),
  );
  line.renderOrder = 10;
  return line;
}
