/**
 * The chip that admits what the map cannot show.
 *
 * The property under test is a negative one and it is the important half: an
 * alert whose entity has no coordinate must be COUNTED somewhere an operator
 * can see, because the alternative is a map that looks calm while the system
 * has noticed something it could not draw.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { GeoOffMapAlertsPanel } from "./GeoPlacementPanel";
import type { GeoAlertOffMap } from "./useGeoAlerts";

function offMap(id: string, reason: GeoAlertOffMap["reason"]): GeoAlertOffMap {
  return {
    id,
    rule_id: "rule-1",
    rule_name: "restart when stuck",
    trigger_kind: "state_dwell",
    severity: "warning",
    status: "succeeded",
    error: null,
    entity_id: `entity-${id}`,
    entity_type: "facility",
    entity_name: "Huntsville Plant",
    state: "stuck",
    operation_run_id: null,
    run_status: null,
    run_error: null,
    created_at: "2026-08-11T00:00:00Z",
    reason,
  };
}

describe("GeoOffMapAlertsPanel", () => {
  it("counts the alerts the map cannot draw", () => {
    const markup = renderToStaticMarkup(
      <GeoOffMapAlertsPanel
        offMap={[
          offMap("a", "no_placement"),
          offMap("b", "unplaceable"),
          offMap("c", "unplaceable"),
        ]}
      />,
    );
    expect(markup).toContain("3 alerts are off-map");
    expect(markup).toContain("(why)");
  });

  it("reads as singular for one", () => {
    const markup = renderToStaticMarkup(
      <GeoOffMapAlertsPanel offMap={[offMap("a", "unplaceable")]} />,
    );
    expect(markup).toContain("1 alert is off-map");
  });

  it("says nothing at all when every alert is on the map", () => {
    // Unlike the placement panel, whose absence would have to be read as "all
    // placed". These alerts are visible as rings, so an empty chip would be
    // chrome spent on nothing in a rail already competing for a quarter of a
    // four-up cell.
    expect(renderToStaticMarkup(<GeoOffMapAlertsPanel offMap={[]} />)).toBe("");
  });

  it("never reports a withheld count", () => {
    // A count of alerts an object policy hid is a bit about hidden
    // facilities. The server does not send one and this must not invent one.
    const markup = renderToStaticMarkup(
      <GeoOffMapAlertsPanel offMap={[offMap("a", "no_placement")]} />,
    );
    // Matched against the visible TEXT rather than the markup, which carries
    // an ``aria-hidden`` attribute on the status dot.
    const text = markup.replace(/<[^>]*>/g, " ").toLowerCase();
    expect(text).not.toContain("withheld");
    expect(text).not.toContain("hidden");
    expect(text).not.toContain("policy");
  });
});
