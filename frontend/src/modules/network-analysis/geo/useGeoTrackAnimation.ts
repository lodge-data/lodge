import { useEffect, useRef, type MutableRefObject } from "react";
import type { Layer } from "@deck.gl/core";
import type { MapboxOverlay } from "@deck.gl/mapbox";

import type { GeoTemporalSelection } from "./geoTemporal";
import {
  GEO_TRACK_CONTEXT_LAYER_ID,
  GEO_TRACK_FIXES_LAYER_ID,
  GEO_TRACK_SUPPLIED_LAYER_ID,
  GEO_TRACK_TRAIL_LAYER_ID,
} from "./geoTracks";
import {
  GEO_ASSET_LABEL_LAYER_ID,
  GEO_ASSET_MARK_BACKGROUND_LAYER_ID,
  GEO_ASSET_MARK_LAYER_ID,
} from "./geoAssetMarks";

type FrameLayers = {
  trailLayers: Layer[];
  markLayers: Layer[];
};

const DYNAMIC_LAYER_IDS = new Set([
  GEO_TRACK_CONTEXT_LAYER_ID,
  GEO_TRACK_SUPPLIED_LAYER_ID,
  GEO_TRACK_FIXES_LAYER_ID,
  GEO_TRACK_TRAIL_LAYER_ID,
  GEO_ASSET_MARK_BACKGROUND_LAYER_ID,
  GEO_ASSET_MARK_LAYER_ID,
  GEO_ASSET_LABEL_LAYER_ID,
]);

function replaceTrackLayers(baseLayers: Layer[], frame: FrameLayers): Layer[] {
  const replacements = new Map(
    [...frame.trailLayers, ...frame.markLayers].map((layer) => [layer.id, layer]),
  );
  return baseLayers.map((layer) =>
    DYNAMIC_LAYER_IDS.has(layer.id) ? (replacements.get(layer.id) ?? layer) : layer,
  );
}

/**
 * Advances moving assets directly through DeckGL's overlay.
 *
 * React owns authoritative replay state and publishes it at a bounded cadence.
 * Display interpolation is deliberately imperative: rerendering the complete
 * geographic canvas on every animation frame makes MapLibre, terrain, labels,
 * and every unrelated analytical layer compete with the vehicle marker.
 */
export function useGeoTrackAnimation({
  overlayRef,
  layers,
  temporal,
  playing,
  frameLayersAt,
}: {
  overlayRef: MutableRefObject<MapboxOverlay | null>;
  layers: Layer[];
  temporal: GeoTemporalSelection;
  playing: boolean;
  frameLayersAt: ((atEpochSeconds: number) => FrameLayers) | null;
}): void {
  const layersRef = useRef(layers);
  const temporalRef = useRef(temporal);
  const frameLayersAtRef = useRef(frameLayersAt);
  const displayedPlayheadRef = useRef(temporal.playheadEpochSeconds);

  useEffect(() => {
    layersRef.current = layers;
    temporalRef.current = temporal;
    frameLayersAtRef.current = frameLayersAt;
    if (!playing) {
      displayedPlayheadRef.current = temporal.playheadEpochSeconds;
      return;
    }
    // useGeoMapLibre publishes the authoritative React layer set first. Put
    // the already-interpolated frame back in the same effect flush so a 5 Hz
    // semantic update cannot flash an older marker position for one frame.
    const overlay = overlayRef.current;
    if (overlay && frameLayersAt) {
      overlay.setProps({
        layers: replaceTrackLayers(
          layers,
          frameLayersAt(displayedPlayheadRef.current),
        ),
      });
    }
  }, [frameLayersAt, layers, overlayRef, playing, temporal]);

  useEffect(() => {
    if (!playing || typeof requestAnimationFrame !== "function") return;

    let animationFrame = 0;
    displayedPlayheadRef.current = Math.max(
      displayedPlayheadRef.current,
      temporalRef.current.playheadEpochSeconds,
    );
    let previousFrameAt = performance.now();

    const draw = (now: number) => {
      const selection = temporalRef.current;
      const authoritative = selection.playheadEpochSeconds;
      const drift = authoritative - displayedPlayheadRef.current;
      const discontinuityThreshold = Math.max(selection.rate * 0.75, 0.25);
      if (Math.abs(drift) > discontinuityThreshold) {
        displayedPlayheadRef.current = authoritative;
      } else {
        displayedPlayheadRef.current = Math.max(
          displayedPlayheadRef.current,
          authoritative,
        );
      }

      displayedPlayheadRef.current = Math.min(
        selection.endEpochSeconds,
        displayedPlayheadRef.current +
          ((now - previousFrameAt) / 1_000) * selection.rate,
      );
      previousFrameAt = now;

      const buildFrame = frameLayersAtRef.current;
      const overlay = overlayRef.current;
      if (buildFrame && overlay) {
        overlay.setProps({
          layers: replaceTrackLayers(
            layersRef.current,
            buildFrame(displayedPlayheadRef.current),
          ),
        });
      }
      if (displayedPlayheadRef.current < selection.endEpochSeconds) {
        animationFrame = requestAnimationFrame(draw);
      }
    };

    animationFrame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(animationFrame);
  }, [overlayRef, playing]);
}
