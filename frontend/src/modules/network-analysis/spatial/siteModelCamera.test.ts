import { describe, expect, it } from "vitest";

import { fitSiteModelCamera } from "./siteModelCamera";

describe("fitSiteModelCamera", () => {
  it("centres and scales a model from its actual geometry", () => {
    const fit = fitSiteModelCamera(
      [
        {
          sourcePosition: [-5, -2, 0],
          targetPosition: [5, 2, 3],
        },
      ],
      1_000,
      600,
    );

    expect(fit.target).toEqual([0, 0, 1.5]);
    expect(fit.zoom).toBeCloseTo(Math.log2(43.2));
  });

  it("has a finite fallback for a scene with no extractable edges", () => {
    expect(fitSiteModelCamera([], 0, 0)).toEqual({
      target: [0, 0, 0],
      zoom: 0,
    });
  });
});
