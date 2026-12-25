import { describe, expect, it } from "vitest";

import { thumbnailCamera, thumbnailKey } from "./geoStyleThumbnail";

describe("thumbnailCamera", () => {
  it("holds the zoom to a scale where a style is legible", () => {
    expect(thumbnailCamera({ zoom: 17 }).zoom).toBe(14);
    expect(thumbnailCamera({ zoom: 0.5 }).zoom).toBe(2);
    expect(thumbnailCamera(null).zoom).toBe(2);
  });

  it("falls back to a known camera when the persisted one is not numeric", () => {
    const camera = thumbnailCamera({ longitude: Number.NaN, latitude: "x" as unknown as number, zoom: 8 });
    expect(Number.isFinite(camera.longitude) && Number.isFinite(camera.latitude)).toBe(true);
    expect(camera.zoom).toBe(8);
  });

  it("snaps the centre so a small pan reuses the render", () => {
    const a = thumbnailCamera({ longitude: -89.384, latitude: 43.074, zoom: 12 });
    const b = thumbnailCamera({ longitude: -89.3841, latitude: 43.0742, zoom: 12 });
    expect(a).toEqual(b);
    expect(thumbnailKey("p", "liberty", "dark", a)).toBe(thumbnailKey("p", "liberty", "dark", b));
  });
});
