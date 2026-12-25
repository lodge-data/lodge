import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SpatialEmptyWorldStatus } from "./SpatialEmptyWorldStatus";

const BASE_PROPS = {
  displayMode: "reconstruction" as const,
  error: null,
  live: false,
  loading: false,
  placementCount: 0,
  playheadEpochSeconds: Date.parse("2026-09-18T15:00:00Z") / 1_000,
  replaying: false,
  onGoLive: () => undefined,
};

describe("SpatialEmptyWorldStatus", () => {
  it("makes an empty reconstruction explicit and recoverable", () => {
    const markup = renderToStaticMarkup(
      <SpatialEmptyWorldStatus {...BASE_PROPS} />,
    );

    expect(markup).toContain("No reconstructed entities at this world time");
    expect(markup).toContain("Return to live");
  });

  it("does not cover a reconstruction that has governed placements", () => {
    expect(
      renderToStaticMarkup(
        <SpatialEmptyWorldStatus {...BASE_PROPS} placementCount={1} />,
      ),
    ).toBe("");
  });

  it("does not call an overlay empty when the source model remains visible", () => {
    expect(
      renderToStaticMarkup(
        <SpatialEmptyWorldStatus {...BASE_PROPS} displayMode="overlay" />,
      ),
    ).toBe("");
  });

  it("omits the live recovery action when the clock is already live", () => {
    const markup = renderToStaticMarkup(
      <SpatialEmptyWorldStatus {...BASE_PROPS} live />,
    );

    expect(markup).toContain("No reconstructed entities at this world time");
    expect(markup).not.toContain("Return to live");
  });
});
