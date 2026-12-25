import { useEffect } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type {
  Deck,
  Layer,
  OrthographicView,
  OrthographicViewState,
  ViewStateChangeParameters,
} from "@deck.gl/core";
import {
  ARROW_BASE_EDGE_LIMIT,
  createGraphDeck,
  createEdgeArrowLayer,
  createEdgeLayer,
  createHighlightEdgeLayer,
  createHighlightNodeLayer,
  createLabelLayer,
  createNodeLayer,
  createSelectedGroupNodeLayer,
  type GraphLabelDatum,
  type Size,
} from "@lodge-labs/gpu-graph";
import {
  createSupplementalEdgeArrowLayer,
  createSupplementalEdgeLayer,
  type SupplementalEdgeLayerData,
} from "./binaryGpuSupplementalEdges";
import type { BinaryGpuScene } from "./binaryGpuScene";

interface UseBinaryGpuDeckLifecycleParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  deckRef: MutableRefObject<Deck<OrthographicView> | null>;
  webglAvailable: boolean;
  setWebglAvailable: Dispatch<SetStateAction<boolean>>;
  handleViewStateChange: (
    params: ViewStateChangeParameters<OrthographicViewState>,
  ) => void;
  getCursor: (state: { isDragging: boolean; isHovering: boolean }) => string;
  size: Size;
  hideBaseEdgeLayer: boolean;
  scene: BinaryGpuScene;
  sceneEdgeArrowLen: number;
  activeSupplementalEdgeData: SupplementalEdgeLayerData;
  highlightedPath: string[];
  getNodeIndexById: (id: string) => number | undefined;
  ringOverlayNodeIds: string[];
  selectedGroupNodeIds: string[];
  labelData: GraphLabelDatum[];
  controllerOptions: {
    dragPan: boolean;
    scrollZoom: boolean;
    doubleClickZoom: boolean;
  };
  baseLayersRef: MutableRefObject<Layer[]>;
}

export function useBinaryGpuDeckLifecycle(
  params: UseBinaryGpuDeckLifecycleParams,
) {
  const {
    containerRef,
    deckRef,
    webglAvailable,
    setWebglAvailable,
    handleViewStateChange,
    getCursor,
    size,
    hideBaseEdgeLayer,
    scene,
    sceneEdgeArrowLen,
    activeSupplementalEdgeData,
    highlightedPath,
    getNodeIndexById,
    ringOverlayNodeIds,
    selectedGroupNodeIds,
    labelData,
    controllerOptions,
    baseLayersRef,
  } = params;

  // Create the Deck instance exactly once, on mount. It must NOT be recreated
  // when ``handleViewStateChange``/``getCursor`` change identity: those change
  // on every ``size`` change, and recreating the Deck resets its camera to
  // ``DEFAULT_VIEW_STATE`` (origin, zoom 1). A resize after the auto-fit would
  // then park the camera in empty space and blank the canvas. The setProps
  // effect below keeps ``onViewStateChange``/``getCursor``/``controller``/
  // ``layers``/``width``/``height`` current on the live instance instead.
  useEffect(() => {
    const container = containerRef.current;
    if (!container || deckRef.current) return;
    // Do not touch deck.gl when WebGL is unavailable: constructing the Deck
    // would kick off an async device init that fails with an uncaught promise
    // rejection and leaves a black canvas. Retry re-runs this effect (via the
    // ``webglAvailable`` dep) once the user re-enables hardware acceleration.
    if (!webglAvailable) return;
    // ``createGraphDeck`` owns the failure policy: a layer error is reported
    // and does not blank the graph, a device error (async WebGL init failure,
    // lost context) or a synchronous construction failure lands here.
    deckRef.current = createGraphDeck({
      parent: container,
      viewId: "network-binary",
      controller: {
        dragPan: true,
        scrollZoom: false,
        doubleClickZoom: true,
      },
      onViewStateChange: handleViewStateChange,
      getCursor,
      onLayerError: (layerId, error) => {
        console.warn("network graph: deck.gl layer error", layerId, error);
      },
      onDeviceError: (error) => {
        console.warn("network graph: WebGL device error", error);
        setWebglAvailable(false);
      },
    });
    if (!deckRef.current) return;
    return () => {
      deckRef.current?.finalize();
      deckRef.current = null;
    };
    // Re-runs only when WebGL availability flips (Retry / context lost); the
    // setProps effect owns live callback/prop updates.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [webglAvailable]);

  useEffect(() => {
    const layers: Layer[] = [];
    if (!hideBaseEdgeLayer) {
      layers.push(createEdgeLayer(scene));
      // Base-edge arrowheads only for graphs small enough that a triangle per
      // edge stays legible; larger graphs get direction from the supplemental
      // (viewport-local) arrows once zoomed in.
      if (scene.edgeWidths.length <= ARROW_BASE_EDGE_LIMIT) {
        layers.push(createEdgeArrowLayer(scene, sceneEdgeArrowLen));
      }
    }
    if (activeSupplementalEdgeData.rendered > 0) {
      layers.push(createSupplementalEdgeLayer(activeSupplementalEdgeData));
      layers.push(
        createSupplementalEdgeArrowLayer(
          activeSupplementalEdgeData,
          sceneEdgeArrowLen,
        ),
      );
    }
    layers.push(createNodeLayer(scene));
    layers.push(
      createHighlightEdgeLayer(scene, highlightedPath, getNodeIndexById),
      createSelectedGroupNodeLayer(
        scene,
        selectedGroupNodeIds,
        getNodeIndexById,
      ),
      createHighlightNodeLayer(scene, ringOverlayNodeIds, getNodeIndexById),
    );
    if (labelData.length > 0) {
      layers.push(createLabelLayer(labelData));
    }
    baseLayersRef.current = layers;

    deckRef.current?.setProps({
      width: size.width,
      height: size.height,
      controller: controllerOptions,
      layers,
      onViewStateChange: handleViewStateChange,
      getCursor,
    });
  }, [
    size,
    scene,
    sceneEdgeArrowLen,
    activeSupplementalEdgeData,
    hideBaseEdgeLayer,
    highlightedPath,
    getNodeIndexById,
    ringOverlayNodeIds,
    selectedGroupNodeIds,
    labelData,
    handleViewStateChange,
    getCursor,
    controllerOptions,
    baseLayersRef,
    deckRef,
  ]);
}
