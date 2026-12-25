import { useCallback, useEffect, useState } from "react";

import type { NetworkPaneHandleRef } from "../paneHandle";
import type {
  SpatialCameraState,
  SpatialDisplayMode,
  SpatialEditTool,
} from "./spatialCanvasTypes";

type DisplayMode = SpatialDisplayMode | "split";
const DISPLAY_MODES = new Set<DisplayMode>([
  "scan",
  "overlay",
  "reconstruction",
  "split",
]);
const EDIT_TOOLS = new Set<SpatialEditTool>(["translate", "rotate", "scale"]);

function vector(value: unknown): [number, number, number] | null {
  if (
    !Array.isArray(value) ||
    value.length !== 3 ||
    !value.every((item) => typeof item === "number" && Number.isFinite(item))
  )
    return null;
  return value as [number, number, number];
}

function camera(value: unknown): SpatialCameraState | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const position = vector(raw.position);
  const target = vector(raw.target);
  return position && target ? { position, target } : null;
}

export function spatialCameraForDisplayMode(
  value: unknown,
  savedDisplayMode: unknown,
  activeDisplayMode: DisplayMode,
): SpatialCameraState | null {
  return savedDisplayMode === activeDisplayMode ? camera(value) : null;
}

export function spatialCameraAfterDisplayModeChange(
  cameraState: SpatialCameraState | null,
  currentDisplayMode: DisplayMode,
  nextDisplayMode: DisplayMode,
): SpatialCameraState | null {
  return currentDisplayMode === nextDisplayMode ? cameraState : null;
}

export function useSpatialPaneState(
  initialState: Record<string, unknown> | null | undefined,
  handleRef?: NetworkPaneHandleRef,
  selection?: {
    entityId: string | null;
    select: (entityId: string | null) => void;
  },
) {
  const initialDisplayMode = DISPLAY_MODES.has(
    initialState?.spatial_display_mode as DisplayMode,
  )
    ? (initialState?.spatial_display_mode as DisplayMode)
    : "overlay";
  const [selectedModelId, setSelectedModelId] = useState<string | null>(
    typeof initialState?.spatial_model_id === "string"
      ? initialState.spatial_model_id
      : null,
  );
  const [observedModelId, setObservedModelId] = useState<string | null>(
    typeof initialState?.spatial_observed_model_id === "string"
      ? initialState.spatial_observed_model_id
      : null,
  );
  const [displayMode, setDisplayModeState] =
    useState<DisplayMode>(initialDisplayMode);
  const [editTool, setEditTool] = useState<SpatialEditTool>(
    EDIT_TOOLS.has(initialState?.spatial_edit_tool as SpatialEditTool)
      ? (initialState?.spatial_edit_tool as SpatialEditTool)
      : "translate",
  );
  const [cameraState, setCameraState] = useState<SpatialCameraState | null>(
    spatialCameraForDisplayMode(
      initialState?.spatial_camera,
      initialState?.spatial_camera_display_mode,
      initialDisplayMode,
    ),
  );
  const [observedCameraState, setObservedCameraState] =
    useState<SpatialCameraState | null>(
      camera(initialState?.spatial_observed_camera),
    );
  const setDisplayMode = useCallback(
    (nextDisplayMode: DisplayMode) => {
      setCameraState((current) =>
        spatialCameraAfterDisplayModeChange(
          current,
          displayMode,
          nextDisplayMode,
        ),
      );
      setDisplayModeState(nextDisplayMode);
    },
    [displayMode],
  );

  useEffect(() => {
    if (!handleRef) return;
    handleRef({
      getState: () => ({
        kind: "ontology",
        spatial_model_id: selectedModelId,
        spatial_observed_model_id: observedModelId,
        spatial_display_mode: displayMode,
        spatial_edit_tool: editTool,
        spatial_camera: cameraState,
        spatial_camera_display_mode: displayMode,
        spatial_observed_camera: observedCameraState,
        selected_node_id: selection?.entityId ?? null,
      }),
      applyCommand: (command) => {
        if (typeof command.spatial_model_id === "string") {
          if (
            command.spatial_model_id !== selectedModelId &&
            !("spatial_camera" in command)
          ) {
            setCameraState(null);
          }
          setSelectedModelId(command.spatial_model_id);
        }
        if (typeof command.spatial_observed_model_id === "string") {
          if (
            command.spatial_observed_model_id !== observedModelId &&
            !("spatial_observed_camera" in command)
          ) {
            setObservedCameraState(null);
          }
          setObservedModelId(command.spatial_observed_model_id);
        }
        if (DISPLAY_MODES.has(command.spatial_display_mode as DisplayMode)) {
          const nextDisplayMode = command.spatial_display_mode as DisplayMode;
          if ("spatial_camera" in command) setDisplayModeState(nextDisplayMode);
          else setDisplayMode(nextDisplayMode);
        }
        if (EDIT_TOOLS.has(command.spatial_edit_tool as SpatialEditTool)) {
          setEditTool(command.spatial_edit_tool as SpatialEditTool);
        }
        if ("spatial_camera" in command)
          setCameraState(camera(command.spatial_camera));
        if ("spatial_observed_camera" in command) {
          setObservedCameraState(camera(command.spatial_observed_camera));
        }
        if (typeof command.select_entity_id === "string") {
          selection?.select(command.select_entity_id);
        } else if (command.clear_selection) {
          selection?.select(null);
        }
        return { ok: true };
      },
    });
    return () => handleRef(null);
  }, [
    cameraState,
    displayMode,
    editTool,
    handleRef,
    observedCameraState,
    observedModelId,
    setDisplayMode,
    selection,
    selectedModelId,
  ]);

  return {
    selectedModelId,
    setSelectedModelId,
    observedModelId,
    setObservedModelId,
    displayMode,
    setDisplayMode,
    editTool,
    setEditTool,
    cameraState,
    setCameraState,
    observedCameraState,
    setObservedCameraState,
  };
}
