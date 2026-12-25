/**
 * When the map is allowed to move, and how often it re-renders while it does.
 *
 * Both of these fail without throwing. A pulse that keeps running in a hidden
 * tab holds a GPU awake behind an operator's work and nobody ever sees it; a
 * phase that changes every frame rebuilds the layer list sixty times a second
 * on a map that looks identical either way.
 */

import { describe, expect, it } from "vitest";

import {
  alertPulsePhaseAt,
  GEO_ALERT_PULSE_STEPS,
  shouldAnimateAlerts,
} from "./useGeoAlertLayers";
import { GEO_ALERT_PULSE_PERIOD_MS } from "./geoAlertLayers";

describe("when the pane is allowed to animate", () => {
  it("moves only for a critical alert", () => {
    // A permanently animating map teaches an operator to ignore motion, at
    // which point the animation has spent the pane's attention budget to
    // convey nothing.
    expect(shouldAnimateAlerts({ hasCritical: true, documentHidden: false })).toBe(
      true,
    );
    expect(shouldAnimateAlerts({ hasCritical: false, documentHidden: false })).toBe(
      false,
    );
  });

  it("stops when the tab is hidden, critical or not", () => {
    expect(shouldAnimateAlerts({ hasCritical: true, documentHidden: true })).toBe(
      false,
    );
    expect(shouldAnimateAlerts({ hasCritical: false, documentHidden: true })).toBe(
      false,
    );
  });
});

describe("the phase is quantized", () => {
  it("takes exactly the declared number of distinct values per breath", () => {
    // Sampled far finer than the quantum: an unquantized phase would produce
    // one value per sample instead of one per step.
    const samples = 1000;
    const phases = new Set<number>();
    for (let index = 0; index < samples; index += 1) {
      phases.add(alertPulsePhaseAt((index / samples) * GEO_ALERT_PULSE_PERIOD_MS));
    }
    expect(phases.size).toBe(GEO_ALERT_PULSE_STEPS);
  });

  it("wraps rather than growing without bound", () => {
    expect(alertPulsePhaseAt(0)).toBe(alertPulsePhaseAt(GEO_ALERT_PULSE_PERIOD_MS));
    expect(alertPulsePhaseAt(GEO_ALERT_PULSE_PERIOD_MS * 7.5)).toBe(
      alertPulsePhaseAt(GEO_ALERT_PULSE_PERIOD_MS * 0.5),
    );
  });

  it("stays inside [0, 1)", () => {
    for (let elapsed = 0; elapsed < GEO_ALERT_PULSE_PERIOD_MS * 3; elapsed += 7) {
      const phase = alertPulsePhaseAt(elapsed);
      expect(phase).toBeGreaterThanOrEqual(0);
      expect(phase).toBeLessThan(1);
    }
  });
});
