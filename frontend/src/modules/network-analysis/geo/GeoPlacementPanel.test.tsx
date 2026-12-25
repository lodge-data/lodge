/**
 * Placement copy.
 *
 * The panel is the pane's answer to "is this map showing me everything", so
 * the words have to survive being read quickly. "5 placeable entities are not
 * on the map" directly under "74 of 79 are placeable" used one word for two
 * meanings, which is how an operator concludes the map is complete.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { GeoPlacementBadge, GeoPlacementPanel } from "./GeoPlacementPanel";
import type { GeoPlacementSummary } from "./geoPlacementSummary";

function summary(
  overrides: Partial<GeoPlacementSummary> = {},
): GeoPlacementSummary {
  return {
    state: "ready",
    placed: 74,
    unplaceable: 5,
    placeable: 79,
    inViewport: 74,
    inViewportCapped: false,
    pending: false,
    drawn: 74,
    sampled: false,
    reasons: [],
    reasonsAvailable: false,
    headline: "74 of 79 placeable entities are on the map.",
    ...overrides,
  };
}

describe("GeoPlacementPanel", () => {
  it("does not call the entities it could not place placeable", () => {
    const markup = renderToStaticMarkup(
      <GeoPlacementPanel summary={summary()} />,
    );
    expect(markup).toContain("5 entities could not be placed");
    expect(markup).not.toContain("5 placeable");
  });

  it("agrees with itself for a single unplaced entity", () => {
    const markup = renderToStaticMarkup(
      <GeoPlacementPanel
        summary={summary({ unplaceable: 1, placeable: 75 })}
      />,
    );
    expect(markup).toContain("1 entity could not be placed");
  });
});

describe("GeoPlacementBadge", () => {
  it("states the placed split without the rail", () => {
    const markup = renderToStaticMarkup(
      <GeoPlacementBadge summary={summary()} />,
    );
    expect(markup).toContain("74 of 79 placed");
    // Amber, because something is missing from this map.
    expect(markup).toContain("bg-amber-400");
  });

  it("reads green only when nothing is hidden", () => {
    const markup = renderToStaticMarkup(
      <GeoPlacementBadge
        summary={summary({ unplaceable: 0, placeable: 74 })}
      />,
    );
    expect(markup).toContain("74 of 74 placed");
    expect(markup).toContain("bg-emerald-400");
  });
});
