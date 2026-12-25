/**
 * The pane's alert halos, and the clock that breathes the critical ones.
 *
 * One hook so the canvas's own wiring is three lines: fetch, layers, chip.
 * Three other workstreams are editing ``GeographicNetworkCanvas`` at the same
 * time, and a feature that spreads a fetch, a memo, an animation frame loop
 * and a visibility listener across that file is a merge conflict per
 * workstream for no benefit.
 *
 * THE CLOCK RUNS ONLY WHEN IT HAS SOMETHING TO SAY. No critical alert, no
 * requestAnimationFrame loop at all -- not a loop that computes an unchanging
 * phase, none. And it stops on ``document.hidden``: browsers already throttle
 * rAF in background tabs, but throttled is not stopped, and a map left open in
 * a tab behind an operator's work has no business holding a GPU awake.
 *
 * The phase is QUANTIZED. A raw elapsed-time phase changes every frame and
 * would rebuild the layer list sixty times a second; at 60 steps per breath
 * the ring is visually continuous and the pane re-renders sixty times per
 * cycle rather than per second.
 */

import { useEffect, useMemo, useRef, useState } from "react";

import {
  buildGeoAlertRings,
  buildGeoAlertRoutes,
  createGeoAlertLayers,
  geoAlertRadiusPx,
  GEO_ALERT_PULSE_PERIOD_MS,
  isRouteStructure,
} from "./geoAlertLayers";
import type { GeoAlertOnMap } from "./useGeoAlerts";
import type { GeoStructure } from "./geoZonesApi";

/** Distinct phases per breath. Sixty is one step per frame at the fastest the
 *  animation could be perceived and is indistinguishable from continuous. */
export const GEO_ALERT_PULSE_STEPS = 60;

/** The phase for an instant, quantized. Exported so a test can assert the
 *  quantization rather than infer it from a render count. */
export function alertPulsePhaseAt(elapsedMs: number): number {
  const step = Math.floor(
    ((elapsedMs % GEO_ALERT_PULSE_PERIOD_MS) / GEO_ALERT_PULSE_PERIOD_MS) *
      GEO_ALERT_PULSE_STEPS,
  );
  return step / GEO_ALERT_PULSE_STEPS;
}

/**
 * Whether the pane should be animating at all.
 *
 * Pure and exported so the two rules can be asserted without a DOM: nothing
 * below critical ever moves, and a hidden tab never moves. A test that could
 * only observe this through a render would be asserting on a frame count,
 * which passes just as happily against a loop that runs and produces the same
 * phase every time -- the exact non-fix this guards.
 */
export function shouldAnimateAlerts({
  hasCritical,
  documentHidden,
}: {
  hasCritical: boolean;
  documentHidden: boolean;
}): boolean {
  return hasCritical && !documentHidden;
}

/**
 * Whether the document is currently hidden, tracked live.
 *
 * Read through state rather than off ``document`` at render time: a component
 * that reads the property during render never learns that it changed, so the
 * loop would keep running in a backgrounded tab exactly as if the check were
 * not there.
 */
function useDocumentHidden(): boolean {
  const [hidden, setHidden] = useState(
    () => typeof document !== "undefined" && document.hidden,
  );
  useEffect(() => {
    if (typeof document === "undefined") return;
    const sync = () => setHidden(document.hidden);
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);
  return hidden;
}

export function useGeoAlertLayers(
  alerts: readonly GeoAlertOnMap[],
  zoom: number,
  modelMatrix?: readonly number[],
  /** Altitude per alert, in the mark buffers' convention. See
   *  {@link buildAlertRingData}: the ring shares the marks' matrix, so it must
   *  share their idea of what a z means. */
  elevationFor?: (alert: GeoAlertOnMap) => number,
  structures: readonly GeoStructure[] = [],
  routeModelMatrix?: readonly number[],
  routeElevationAt?: (position: [number, number]) => number,
  routeElevationRevision = 0,
) {
  const radiusPx = geoAlertRadiusPx(zoom);
  const routes = useMemo(() => {
    // The revision is a terrain-readiness signal. It deliberately does not
    // change on camera movement, so alert paths are sampled once after DEM
    // tiles arrive and remain stable while the operator navigates.
    void routeElevationRevision;
    return buildGeoAlertRoutes(alerts, structures, routeElevationAt);
  }, [alerts, routeElevationAt, routeElevationRevision, structures]);
  const routeAlertIds = useMemo(
    () =>
      new Set(
        alerts
          .filter((alert) =>
            structures.some(
              (structure) =>
                isRouteStructure(structure) &&
                (structure.entity_id === alert.entity_id ||
                  (structure.entity_type === "route" &&
                    alert.rule_name
                      .toLowerCase()
                      .includes(structure.label.toLowerCase()))),
            ),
          )
          .map((alert) => alert.id),
      ),
    [alerts, structures],
  );
  const rings = useMemo(
    () =>
      buildGeoAlertRings(
        alerts.filter((alert) => !routeAlertIds.has(alert.id)),
        elevationFor,
        radiusPx,
      ),
    [alerts, elevationFor, radiusPx, routeAlertIds],
  );
  const hidden = useDocumentHidden();
  const [phase, setPhase] = useState(0);
  const startedAt = useRef(0);

  const animating = shouldAnimateAlerts({
    hasCritical: rings.critical !== null,
    documentHidden: hidden,
  });

  useEffect(() => {
    if (!animating) return;
    if (typeof requestAnimationFrame !== "function") return;
    let frame = 0;
    // Re-anchored on each start rather than kept across pauses: resuming from
    // a hidden tab should begin a fresh breath, not jump to wherever the ring
    // would have been had it kept going.
    startedAt.current = 0;
    const tick = (now: number) => {
      if (startedAt.current === 0) startedAt.current = now;
      // Set unconditionally: React bails out of a re-render when the value is
      // unchanged, which is exactly what the quantization is for.
      setPhase(alertPulsePhaseAt(now - startedAt.current));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [animating]);

  return useMemo(
    () =>
      createGeoAlertLayers({
        rings,
        routes,
        pulsePhase: animating ? phase : 0,
        modelMatrix,
        routeModelMatrix: routeElevationAt ? undefined : routeModelMatrix,
      }),
    [
      rings,
      routes,
      animating,
      modelMatrix,
      phase,
      routeElevationAt,
      routeModelMatrix,
    ],
  );
}
