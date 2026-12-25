// @vitest-environment jsdom
import { act, createElement, useState } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { GeoMapLegend } from "./GeoMapLegend";
import { keyedGeoOverlays, type GeoImageOverlay, type GeoTileOverlay } from "./geoOverlays";

const noise: GeoImageOverlay = {
  kind: "image",
  id: "noise",
  provider: "project",
  label: "Modelled noise",
  attribution: "",
  opacity: 0.6,
  draw_order: 10,
  image_url: "noise/image/v1.png",
  bounds: [-77.62, 37.05, -77.58, 37.08],
  legend: {
    title: "dBA",
    stops: [
      { color: "#fde725", label: "55 to 60" },
      { color: "#21918c", label: "60 to 65" },
    ],
  },
};

const hillshade: GeoImageOverlay = { ...noise, id: "hillshade", label: "Hillshade", draw_order: -5, legend: null };

const radar: GeoTileOverlay = {
  kind: "tiles",
  id: "radar",
  provider: "rainviewer",
  label: "Precipitation radar",
  attribution: "RainViewer",
  opacity: 0.7,
  draw_order: 0,
  tile_size: 256,
  max_zoom: 12,
  tile_template: "radar/{token}/{z}/{x}/{y}.png",
  frames: [],
};

describe("keyedGeoOverlays", () => {
  it("lists project overlays always and a deployment overlay only while on, nearest first", () => {
    expect(keyedGeoOverlays([radar, hillshade, noise], [], true).map((o) => o.id)).toEqual([
      "noise",
      "hillshade",
    ]);
    expect(keyedGeoOverlays([radar, hillshade, noise], ["radar"], true).map((o) => o.id)).toEqual([
      "noise",
      "radar",
      "hillshade",
    ]);
  });

  it("lists only what is on when nothing can switch overlays", () => {
    expect(keyedGeoOverlays([radar, noise], ["noise"], false).map((o) => o.id)).toEqual(["noise"]);
    expect(keyedGeoOverlays([radar, noise], [], false)).toEqual([]);
  });
});

describe("the overlay rows in the map key", () => {
  it("earns the key on its own: a project overlay alone still shows it", () => {
    const markup = renderToStaticMarkup(
      createElement(GeoMapLegend, {
        overlays: { catalogue: [noise], active: [], onActiveChange: () => undefined },
      }),
    );
    expect(markup).toContain('data-testid="geo-map-legend"');
    expect(markup).toContain('data-testid="geo-legend-overlay-noise"');
    expect(markup).toContain('aria-pressed="false"');
    // The overlay's own legend appears only while it is drawn.
    expect(markup).not.toContain("55 to 60");
  });

  it("stays absent with only an unused deployment overlay", () => {
    const markup = renderToStaticMarkup(
      createElement(GeoMapLegend, {
        overlays: { catalogue: [radar], active: [], onActiveChange: () => undefined },
      }),
    );
    expect(markup).toBe("");
  });

  it("switches an overlay on and shows its legend stops", async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    const changes = vi.fn();
    function Harness() {
      const [active, setActive] = useState<string[]>([]);
      return createElement(GeoMapLegend, {
        overlays: {
          catalogue: [noise, radar],
          active,
          onActiveChange: (ids: string[]) => {
            changes(ids);
            setActive(ids);
          },
        },
      });
    }
    try {
      await act(async () => root.render(createElement(Harness)));
      const toggle = host.querySelector<HTMLButtonElement>('[data-testid="geo-legend-overlay-noise"]');
      expect(toggle?.getAttribute("aria-pressed")).toBe("false");
      await act(async () => toggle!.click());
      expect(changes).toHaveBeenLastCalledWith(["noise"]);
      expect(toggle?.getAttribute("aria-pressed")).toBe("true");
      const key = host.querySelector('[data-testid="geo-legend-overlay-noise-key"]');
      expect(key?.textContent).toContain("dBA");
      expect(key?.textContent).toContain("55 to 60");
      expect(key?.textContent).toContain("60 to 65");
      const swatches = key?.querySelectorAll<HTMLElement>("li span[aria-hidden]");
      expect(swatches?.[0]?.style.backgroundColor).toBe("rgb(253, 231, 37)");
      await act(async () => toggle!.click());
      expect(changes).toHaveBeenLastCalledWith([]);
      expect(host.querySelector('[data-testid="geo-legend-overlay-noise-key"]')).toBeNull();
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
