/**
 * Construct the Deck a graph draws into, with the failure policy every graph
 * canvas needs.
 *
 * Two failures look alike and must be handled differently. A layer that fails
 * to render carries a ``layer`` and must not blank the graph, so it is only
 * reported. A device failure (WebGL never initialized, or the context was
 * lost) has no layer, and the canvas cannot recover from it without a new
 * Deck, so the caller is told to stop drawing.
 */

import {
  Deck,
  OrthographicView,
  type OrthographicViewState,
  type ViewStateChangeParameters,
} from "@deck.gl/core";
import { NODE_PICKING_RADIUS_PX } from "./lasso.ts";
import { cappedDevicePixelRatio, DEFAULT_VIEW_STATE } from "./viewport.ts";

export interface GraphDeckOptions {
  parent: HTMLDivElement;
  /** View id. Distinct ids let two graphs share a page without sharing
   *  picking state. */
  viewId?: string;
  controller: {
    dragPan: boolean;
    scrollZoom: boolean | { smooth?: boolean; speed?: number };
    doubleClickZoom: boolean;
  };
  onViewStateChange: (
    params: ViewStateChangeParameters<OrthographicViewState>,
  ) => void;
  getCursor?: (state: { isDragging: boolean; isHovering: boolean }) => string;
  /** The device is gone. Stop drawing and offer a retry. */
  onDeviceError: (error: Error) => void;
  /** A single layer failed. Defaults to a console warning. */
  onLayerError?: (layerId: string, error: Error) => void;
  /** Called after every frame. Used for frame-time measurement. */
  onAfterRender?: () => void;
}

/**
 * A Deck for a graph, or ``null`` when WebGL failed synchronously (the caller
 * then shows its unavailable state instead of a black canvas).
 */
export function createGraphDeck(
  options: GraphDeckOptions,
): Deck<OrthographicView> | null {
  try {
    return new Deck<OrthographicView>({
      parent: options.parent,
      views: new OrthographicView({ id: options.viewId ?? "network-binary" }),
      controller: options.controller,
      useDevicePixels: cappedDevicePixelRatio(),
      pickingRadius: NODE_PICKING_RADIUS_PX,
      initialViewState: DEFAULT_VIEW_STATE,
      onViewStateChange: options.onViewStateChange,
      // Optional callbacks are spread in only when given: Deck merges props
      // over its defaults, so an explicit ``undefined`` would replace a
      // default no-op with something Deck then calls.
      ...(options.getCursor ? { getCursor: options.getCursor } : {}),
      ...(options.onAfterRender ? { onAfterRender: options.onAfterRender } : {}),
      onError: (error, layer) => {
        if (layer) {
          if (options.onLayerError) options.onLayerError(layer.id, error);
          else console.warn("gpu-graph: deck.gl layer error", layer.id, error);
          return;
        }
        options.onDeviceError(error);
      },
    });
  } catch (error) {
    options.onDeviceError(
      error instanceof Error ? error : new Error(String(error)),
    );
    return null;
  }
}
