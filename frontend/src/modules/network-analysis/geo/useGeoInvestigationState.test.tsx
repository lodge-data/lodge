import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { useGeoInvestigationState } from "./useGeoInvestigationState";

function GeoStateProbe({ initialState }: { initialState: Record<string, unknown> }) {
  const state = useGeoInvestigationState(initialState);
  return (
    <output
      data-camera={JSON.stringify(state.camera)}
      data-imagery={String(state.showImagery)}
      data-labels={String(state.showLabels)}
      data-mode={state.mapMode}
      data-relationships={String(state.showRelationships)}
      data-trails={String(state.showTrails)}
      data-all-time={String(state.allTime)}
      data-basemap-style={String(state.basemapStyle)}
      data-place-labels={state.placeLabels}
      data-place-label-size={state.placeLabelSize}
      data-region-level={state.regionLevel}
      data-region-entity-type={state.regionEntityType ?? "none"}
      data-overlays={state.overlays.join(",") || "none"}
      data-region-counts={String(state.regionCounts)}
      data-render-modes={
        [...state.renderModes]
          .map(([type, mode]) => `${type}:${mode}`)
          .sort()
          .join(",") || "none"
      }
    />
  );
}

describe("geographic initial pane state", () => {
  it("starts at all recorded time when no preference was saved", () => {
    expect(renderToStaticMarkup(<GeoStateProbe initialState={{}} />))
      .toContain('data-all-time="true"');
  });

  it("preserves an explicit saved time selection", () => {
    expect(renderToStaticMarkup(<GeoStateProbe initialState={{ geo_all_time: false }} />))
      .toContain('data-all-time="false"');
  });
  it("hydrates every visible map setting before the first render", () => {
    const camera = {
      longitude: -89.5,
      latitude: 43.5,
      zoom: 6,
      pitch: 0,
      bearing: 0,
    };
    const markup = renderToStaticMarkup(
      <GeoStateProbe
        initialState={{
          geo_camera: camera,
          geo_map_mode: "clusters",
          geo_show_labels: true,
          geo_show_relationships: true,
          geo_show_trails: true,
          geo_show_imagery: true,
          geo_all_time: true,
          geo_basemap_style: "positron",
          geo_place_labels: "normal",
          geo_place_label_size: "large",
          geo_region_level: "state",
          geo_region_entity_type: "country",
          geo_region_counts: false,
          geo_overlays: ["radar", "Radar ", 3],
        }}
      />,
    );
    expect(markup).toContain('data-region-level="state"');
    expect(markup).toContain('data-region-entity-type="country"');
    expect(markup).toContain('data-overlays="radar"');
    expect(markup).toContain('data-region-counts="false"');

    expect(markup).toContain('data-all-time="true"');
    expect(markup).toContain('data-basemap-style="positron"');
    expect(markup).toContain('data-place-labels="normal"');
    expect(markup).toContain('data-place-label-size="large"');
    expect(markup).toContain('data-mode="clusters"');
    expect(markup).toContain('data-labels="true"');
    expect(markup).toContain('data-relationships="true"');
    expect(markup).toContain('data-trails="true"');
    expect(markup).toContain('data-imagery="true"');
    expect(markup).toContain(
      `data-camera="${JSON.stringify(camera).replaceAll('"', "&quot;")}"`,
    );
  });

  it("falls back safely when the map mode is invalid", () => {
    const markup = renderToStaticMarkup(
      <GeoStateProbe initialState={{ geo_map_mode: "unknown" }} />,
    );

    expect(markup).toContain('data-mode="points"');
    expect(markup).toContain('data-labels="false"');
    // No chosen style follows the theme; place names default to quiet.
    expect(markup).toContain('data-basemap-style="null"');
    expect(markup).toContain('data-place-labels="quiet"');
    expect(markup).toContain('data-place-label-size="normal"');
    expect(markup).toContain('data-region-level="auto"');
    expect(markup).toContain('data-region-counts="true"');
  });
});

describe("keyed regions", () => {
  it("is a plain count map unless a non-empty entity type keys the regions", () => {
    expect(renderToStaticMarkup(<GeoStateProbe initialState={{}} />))
      .toContain('data-region-entity-type="none"');
    expect(renderToStaticMarkup(<GeoStateProbe initialState={{ geo_region_entity_type: "  " }} />))
      .toContain('data-region-entity-type="none"');
    expect(renderToStaticMarkup(<GeoStateProbe initialState={{ geo_region_entity_type: " country " }} />))
      .toContain('data-region-entity-type="country"');
  });
});

describe("per-layer render mode", () => {
  const render = (initialState: Record<string, unknown>) =>
    renderToStaticMarkup(<GeoStateProbe initialState={initialState} />);

  it("has no overrides by default, so every type renders as it declares", () => {
    // The ontology's ``geo_binding.render_as`` is the durable answer. An
    // override that defaulted to anything would quietly outrank it.
    expect(render({})).toContain('data-render-modes="none"');
  });

  it("carries both directions", () => {
    // Forcing a declared-cluster layer back to points is half the control: a
    // one-way override cannot undo the declaration for a single look.
    expect(
      render({
        geo_render_modes: { news_item: "cluster", country: "point" },
      }),
    ).toContain('data-render-modes="country:point,news_item:cluster"');
  });

  it("drops a mode it does not know rather than guessing", () => {
    expect(
      render({ geo_render_modes: { a: "heat", b: "", c: null, d: "cluster" } }),
    ).toContain('data-render-modes="d:cluster"');
  });

  it("ignores a payload that is not an object of modes", () => {
    expect(render({ geo_render_modes: ["news_item"] })).toContain(
      'data-render-modes="none"',
    );
    expect(render({ geo_render_modes: "cluster" })).toContain(
      'data-render-modes="none"',
    );
  });
});
