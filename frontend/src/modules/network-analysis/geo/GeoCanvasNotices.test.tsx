import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { GeoEmptyNotices } from "./GeoCanvasNotices";
import type { GeoPlacementSummary } from "./geoPlacementSummary";

/** Placements exist project-wide, but the served window packed no node. */
const EMPTY_VIEWPORT: GeoPlacementSummary = {
  state: "empty_viewport",
  placed: 3809,
  unplaceable: 1098,
  placeable: 4907,
  inViewport: 0,
  inViewportCapped: false,
  drawn: 0,
  sampled: false,
  reasons: [],
  reasonsAvailable: false,
  pending: false,
  headline: "3,809 of 4,907 placeable entities are on the map.",
};

function render(props: Partial<Parameters<typeof GeoEmptyNotices>[0]>) {
  return renderToStaticMarkup(
    <GeoEmptyNotices
      wrongSpace={false}
      missing={false}
      summary={EMPTY_VIEWPORT}
      {...props}
    />,
  );
}

describe("GeoEmptyNotices, empty viewport", () => {
  it("blames the camera only when the camera is the only thing narrowing", () => {
    const markup = render({});

    expect(markup).toContain("Zoom out or pan to where the data is");
  });

  it("names the contradiction when a focus and a type filter disagree", () => {
    // The production report: the pane was focused on a natural_hazard while
    // the layer filter admitted only countries. The neighbourhood and the
    // type filter select disjoint sets, so the window is empty at every zoom
    // -- and the pane told the operator to pan.
    const markup = render({ hasFocus: true, hasTypeFilter: true });

    expect(markup).toContain(
      "Nothing matches the focus and the type filter together",
    );
    expect(markup).not.toContain("Zoom out or pan to where the data is");
  });

  it("offers a way out of an impossible selection", () => {
    const markup = render({
      hasFocus: true,
      hasTypeFilter: true,
      onClearFocus: () => {},
    });

    expect(markup).toContain("Clear focus");
  });

  it("points at the type filter when only the type filter narrows", () => {
    const markup = render({ hasTypeFilter: true });

    expect(markup).toContain("widen the type filter");
  });

  it("says nothing at all while a window is still in flight", () => {
    const markup = render({
      summary: { ...EMPTY_VIEWPORT, pending: true },
    });

    expect(markup).toBe("");
  });
});
