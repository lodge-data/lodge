/**
 * Which alerts belong to the object an operator just clicked.
 *
 * The response is split by whether the MAP can draw a row. The panel does not
 * care about that split at all: someone who clicked a facility wants
 * everything the system noticed about it, including the alerts the map could
 * not show -- which are, by construction, the ones they could not have found
 * any other way.
 */

import { describe, expect, it } from "vitest";

import { alertsForEntity, geoAlertsThroughPlayhead } from "./useGeoAlerts";
import type { GeoAlertOffMap, GeoAlertOnMap } from "./useGeoAlerts";

const base = {
  rule_id: "rule-1",
  rule_name: "restart when stuck",
  trigger_kind: "state_dwell",
  severity: "warning" as const,
  status: "succeeded",
  error: null,
  entity_type: "facility",
  entity_name: "Huntsville Plant",
  state: "stuck",
  operation_run_id: null,
  run_status: null,
  run_error: null,
  created_at: "2026-08-11T00:00:00Z",
};

const drawn: GeoAlertOnMap = {
  ...base,
  id: "drawn",
  entity_id: "entity-1",
  longitude: -86.58,
  latitude: 34.73,
};

const undrawable: GeoAlertOffMap = {
  ...base,
  id: "undrawable",
  entity_id: "entity-1",
  reason: "unplaceable",
};

const someoneElses: GeoAlertOnMap = {
  ...drawn,
  id: "other",
  entity_id: "entity-2",
};

describe("alertsForEntity", () => {
  it("returns both the drawn and the undrawable alerts for one object", () => {
    const rows = alertsForEntity(
      { alerts: [drawn, someoneElses], off_map: [undrawable] },
      "entity-1",
    );
    expect(rows.map((row) => row.id)).toEqual(["drawn", "undrawable"]);
  });

  it("returns nothing for another object", () => {
    const rows = alertsForEntity(
      { alerts: [drawn], off_map: [undrawable] },
      "entity-3",
    );
    expect(rows).toEqual([]);
  });

  it("never matches a firing that has no entity at all", () => {
    // A project-level scheduled firing belongs to the project, not to whatever
    // object happens to be selected.
    const projectLevel: GeoAlertOffMap = {
      ...undrawable,
      id: "project-level",
      entity_id: null,
      reason: "no_placement",
    };
    expect(
      alertsForEntity({ alerts: [], off_map: [projectLevel] }, null),
    ).toEqual([]);
    expect(
      alertsForEntity({ alerts: [], off_map: [projectLevel] }, "entity-1"),
    ).toEqual([]);
  });
});

describe("geoAlertsThroughPlayhead", () => {
  it("reveals incidents only once the replay reaches their detected time", () => {
    const first = {
      ...drawn,
      id: "first",
      created_at: "2026-08-11T10:00:00Z",
    };
    const future = {
      ...drawn,
      id: "future",
      created_at: "2026-08-11T11:00:00Z",
    };
    const visible = geoAlertsThroughPlayhead(
      { alerts: [first, future], off_map: [] },
      Date.parse("2026-08-11T10:30:00Z") / 1_000,
    );
    expect(visible.alerts.map((alert) => alert.id)).toEqual(["first"]);
  });

  it("does not invent a detection time for legacy malformed rows", () => {
    expect(
      geoAlertsThroughPlayhead(
        { alerts: [{ ...drawn, created_at: null }], off_map: [] },
        Number.MAX_SAFE_INTEGER,
      ).alerts,
    ).toEqual([]);
  });
});
