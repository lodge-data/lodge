/**
 * When the geographic camera moves itself.
 *
 * This file used to own a ``Deck`` as well: the pane constructed its own WebGL
 * canvas, its own ``MapView`` and its own controller, and the zoom and pitch
 * ranges were stated as controller options because deck's ``MapState``
 * constrains a gesture and then derives the rest of the view state from the
 * constrained value. MapLibre owns the canvas and the camera now, so those
 * ranges are constructor options on the map (see ``useGeoMapLibre``) for
 * exactly the same reason, and the controller that used to enforce them is
 * gone.
 *
 * What is left is the one camera decision that is the PANE's rather than the
 * operator's: framing an artifact when it arrives.
 */

import { useEffect } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { MapViewState } from "@deck.gl/core";

import { geoFitCamera } from "./geoCamera";
import type { GeoViewportBounds } from "./geoCoordinates";

interface UseGeoCameraFitParams {
  /** Bounds of the placed nodes, or null when there are none to fit. */
  bounds: GeoViewportBounds | null;
  /** Identity of the artifact the bounds came from. The camera fits once per
   *  identity: refitting on every window would yank the camera back each time
   *  a pan loaded more nodes. */
  signature: string | null;
  size: { width: number; height: number };
  maxZoom: number;
  fittedSignatureRef: MutableRefObject<string | null>;
  setViewState: Dispatch<SetStateAction<MapViewState>>;
}

export function useGeoCameraFit({
  bounds,
  signature,
  size,
  maxZoom,
  fittedSignatureRef,
  setViewState,
}: UseGeoCameraFitParams) {
  useEffect(() => {
    if (!bounds || !signature || size.width === 0) return;
    if (fittedSignatureRef.current === signature) return;
    fittedSignatureRef.current = signature;
    // ``geoFitCamera`` owns what the fit decides -- including the pitch, and
    // including that it carries no bearing, so the spread preserves whatever
    // heading the operator had set. This hook owns only WHEN a fit happens.
    setViewState((previous) => ({
      ...previous,
      ...geoFitCamera(bounds, size, { maxZoom }),
    }));
  }, [bounds, signature, size, maxZoom, fittedSignatureRef, setViewState]);
}
