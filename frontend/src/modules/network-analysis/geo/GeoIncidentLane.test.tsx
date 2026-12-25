import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { GeoIncidentLane } from "./GeoIncidentLane";
import { geoIncidentEvents } from "./geoIncidentEvents";
import { positionGeoIncidents } from "./geoIncidentEvents";
import type {
  GeoAlert,
  GeoAlertOnMap,
  UseGeoAlertsResult,
} from "./useGeoAlerts";

const START = 1_700_000_000;

function incident(
  id: string,
  createdAt: string | null,
  severity: GeoAlert["severity"] = "warning",
): GeoAlertOnMap {
  return {
    id,
    rule_id: `rule-${id}`,
    rule_name: `Rule ${id}`,
    trigger_kind: "state_entry",
    severity,
    status: "succeeded",
    error: null,
    entity_id: `entity-${id}`,
    entity_name: `Asset ${id}`,
    entity_type: "vehicle",
    state: "delayed",
    operation_run_id: null,
    run_status: null,
    run_error: null,
    created_at: createdAt,
    latitude: 41.9,
    longitude: -87.6,
  };
}

function result(
  overrides: Partial<UseGeoAlertsResult> = {},
): UseGeoAlertsResult {
  return {
    alerts: [],
    off_map: [],
    total: 0,
    truncated: false,
    cap: 500,
    loading: false,
    failed: false,
    refresh: vi.fn(),
    ...overrides,
  };
}

describe("GeoIncidentLane", () => {
  it("orders valid on-map and off-map incidents and drops undated rows", () => {
    const early = incident(
      "early",
      new Date((START + 60) * 1_000).toISOString(),
    );
    const late = incident(
      "late",
      new Date((START + 600) * 1_000).toISOString(),
    );

    expect(
      geoIncidentEvents({
        alerts: [late],
        off_map: [
          { ...incident("none", null), reason: "no_placement" },
          { ...early, reason: "unplaceable" },
        ],
      }),
    ).toEqual([{ ...early, reason: "unplaceable" }, late]);
  });

  it("renders compact accessible markers and honest truncation", () => {
    const markup = renderToStaticMarkup(
      <GeoIncidentLane
        incidents={result({
          alerts: [
            incident(
              "critical",
              new Date((START + 300) * 1_000).toISOString(),
              "critical",
            ),
          ],
          total: 501,
          truncated: true,
        })}
        selection={{
          startEpochSeconds: START,
          endEpochSeconds: START + 600,
          playheadEpochSeconds: START,
          rate: 60,
        }}
        onSelect={vi.fn()}
      />,
    );

    expect(markup).toContain("1+ incidents");
    expect(markup).toContain('aria-label="critical incident: Rule critical"');
    expect(markup).toContain("left:calc(50% + 0px)");
  });

  it("fans coincident end events inward so each remains clickable", () => {
    const events = [
      incident("one", new Date((START + 600) * 1_000).toISOString()),
      incident("two", new Date((START + 600) * 1_000).toISOString()),
      incident("three", new Date((START + 600) * 1_000).toISOString()),
    ];
    const positioned = positionGeoIncidents(events, START, START + 600);
    expect(positioned.map(({ left }) => left)).toEqual([100, 100, 100]);
    expect(positioned.map(({ offsetPx }) => offsetPx)).toEqual([-44, -22, 0]);
  });
});
