import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { GeoMapLegend } from "./GeoMapLegend";

const OBSERVED_ROW = {
  id: "observed" as const,
  label: "Observed (breadcrumbs)",
  color: [251, 176, 52, 255] as [number, number, number, number],
  shapeLabel: "Faint line between dated places",
  count: 3,
};

describe("GeoMapLegend", () => {
  it("starts collapsed in a compact map while retaining an accessible key", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend compact aggregate={{ kind: "clusters", clusteredCount: 20, singletonCount: 1 }} />,
    );
    expect(markup).toContain('data-testid="show-geo-map-legend"');
    expect(markup).toContain('aria-label="Show map legend"');
    expect(markup).not.toContain('data-testid="geo-map-legend"');
  });

  it("shows only the operational rows their layers earn", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend trackEntries={[OBSERVED_ROW]} showAlerts showActionRings />,
    );

    expect(markup).toContain('data-testid="geo-map-legend"');
    // Named by the code that drew the line, never as a road it did not follow.
    expect(markup).toContain("Observed (breadcrumbs)");
    expect(markup).not.toContain("Route (road-backed)");
    expect(markup).toContain("Alert");
    expect(markup).toContain("Action available (live)");
    expect(markup).toContain("Close map legend");

    const alertsOnly = renderToStaticMarkup(<GeoMapLegend showAlerts />);
    expect(alertsOnly).toContain("Alert");
    expect(alertsOnly).not.toContain("Observed (breadcrumbs)");
    expect(alertsOnly).not.toContain("Action available (live)");
  });

  it("renders nothing at all with no earned rows and no color channel", () => {
    expect(renderToStaticMarkup(<GeoMapLegend />)).toBe("");
  });

  it("adds plan encodings only when they are visible", () => {
    const base = renderToStaticMarkup(<GeoMapLegend trackEntries={[OBSERVED_ROW]} />);
    expect(base).not.toContain("Planned recovery");

    const live = renderToStaticMarkup(<GeoMapLegend showActionPlans />);
    expect(live).toContain("Planned recovery");
    expect(live).not.toContain("Alternative");

    const withAlternative = renderToStaticMarkup(
      <GeoMapLegend showActionPlans showAlternativeRoute />,
    );
    expect(withAlternative).toContain("Alternative");

    const cleared = renderToStaticMarkup(
      <GeoMapLegend
        showActionPlans
        routeState={{ color: [22, 133, 91, 255], label: "Cleared" }}
      />,
    );
    expect(cleared).toContain("Selected route · Cleared");
    expect(cleared).not.toContain("Planned recovery");
  });

  it("explains the active entity-state colors", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        stateEntries={[
          { label: "Recovered", color: "rgb(74 222 128)", count: 3 },
          { label: "Needs visit", color: "rgb(245 158 11)", count: 2 },
        ]}
      />,
    );
    expect(markup).toContain("Entity state");
    expect(markup).toContain("Recovered");
    expect(markup).toContain("Needs visit");
    expect(markup).toContain(">3<");
  });
});

describe("GeoMapLegend color key", () => {
  it("states the active categorical color channel with its overflow tail", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={{
          label: "high school",
          model: {
            kind: "categorical",
            rows: [
              { key: "prop-A", label: "Holy Names Academy", color: "rgb(1 2 3)", count: 57 },
            ],
            hiddenCount: 7323,
            noValueCount: 16878,
          },
        }}
      />,
    );
    expect(markup).toContain("Colored by high school");
    expect(markup).toContain("Holy Names Academy");
    expect(markup).toContain(">57<");
    expect(markup).toContain("+7323 more values");
    expect(markup).toContain("No value");
    expect(markup).toContain(">16,878<");
  });

  it("states a numeric channel as its ramp domain", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={{
          label: "height in",
          model: {
            kind: "numeric",
            min: 50,
            max: 89,
            gradient: "linear-gradient(to right, rgb(0 0 0), rgb(9 9 9))",
            noValueCount: 3,
          },
        }}
      />,
    );
    expect(markup).toContain("Colored by height in");
    expect(markup).toContain(">50<");
    expect(markup).toContain(">89<");
    expect(markup).toContain("No value");
  });

  it("relays the loading message instead of an empty key", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={{
          label: "class year",
          model: {
            kind: "empty",
            message:
              "Loading class year. Nodes stay coloured by entity type until it arrives.",
          },
        }}
      />,
    );
    expect(markup).toContain("Colored by class year");
    expect(markup).toContain("Loading class year");
  });

  it("keys a color channel alone, without any operational rows", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={{
          label: "class year",
          model: {
            kind: "categorical",
            rows: [{ key: "prop-So.", label: "So.", color: "rgb(1 2 3)", count: 9 }],
            hiddenCount: 0,
            noValueCount: 0,
          },
        }}
      />,
    );
    expect(markup).toContain('data-testid="geo-map-legend"');
    expect(markup).toContain("Colored by class year");
    expect(markup).not.toContain("Observed (breadcrumbs)");
  });
});

describe("GeoMapLegend aggregate key", () => {
  const colorLegend = {
    label: "type",
    model: {
      kind: "categorical" as const,
      rows: [{ key: "person", label: "person", color: "rgb(1 2 3)", count: 142 }],
      hiddenCount: 0,
      noValueCount: 0,
    },
  };

  it("keys bubbles by count and keeps the colour channel for the singletons", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={colorLegend}
        aggregate={{ kind: "clusters", clusteredCount: 120, singletonCount: 22 }}
      />,
    );
    expect(markup).toContain('data-testid="geo-cluster-key"');
    expect(markup).toContain("Grouped entities");
    expect(markup).toContain("120 grouped, 22 shown individually");
    expect(markup).toContain("Colored by type");
  });

  it("replaces the colour channel with the density ramp in heat mode", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend colorLegend={colorLegend} aggregate={{ kind: "heat", pointCount: 142 }} />,
    );
    expect(markup).toContain("Entity density");
    expect(markup).toContain("142 placed entities, one count each");
    expect(markup).not.toContain("Colored by type");
  });

  it("keys region fills by count with the boundary kind and the readings", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={colorLegend}
        aggregate={{
          kind: "regions",
          counts: {
            kind: "state",
            members: new Map([
              ["WI", [0, 1, 2]],
              ["MN", [3]],
            ]),
            counted: 4,
            unassigned: 2,
            max: 3,
          },
          loading: false,
          failed: false,
        }}
      />,
    );
    expect(markup).toContain("Entities by state or province");
    expect(markup).toContain("4 entities in 2 regions");
    expect(markup).toContain("2 placed outside any boundary");
    expect(markup).not.toContain("Colored by type");
  });

  it("keys region fills by the entity property when the map is keyed", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        colorLegend={{ ...colorLegend, label: "risk score" }}
        aggregate={{
          kind: "regions",
          counts: {
            kind: "state",
            members: new Map([
              ["WI", [0]],
              ["MN", [1]],
            ]),
            counted: 2,
            unassigned: 0,
            max: 1,
          },
          values: { values: new Map([["WI", 12], ["MN", 74.5]]), min: 12, max: 74.5 },
          loading: false,
          failed: false,
        }}
      />,
    );
    expect(markup).toContain("risk score by state or province");
    expect(markup).toContain("12");
    expect(markup).toContain("74.5");
    expect(markup).toContain("2 regions with a value");
    expect(markup).not.toContain("entities in");
  });

  it("says the keyed values are still being prepared instead of showing counts", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        aggregate={{
          kind: "regions",
          counts: {
            kind: "country",
            members: new Map([["CN", [0]], ["US", [1]]]),
            counted: 2,
            unassigned: 0,
            max: 1,
          },
          values: null,
          pendingValueLabel: "cii score",
          loading: false,
          failed: false,
        }}
      />,
    );
    expect(markup).toContain("cii score by country");
    expect(markup).toContain("Preparing the cii score values");
    expect(markup).not.toContain("entities in");
  });

  it("says what the region key is waiting on", () => {
    const loading = renderToStaticMarkup(
      <GeoMapLegend aggregate={{ kind: "regions", counts: null, loading: true, failed: false }} />,
    );
    expect(loading).toContain("Loading boundaries");
    const failed = renderToStaticMarkup(
      <GeoMapLegend aggregate={{ kind: "regions", counts: null, loading: false, failed: true }} />,
    );
    expect(failed).toContain("Boundaries could not be loaded.");
  });

  it("names the history mark colours with their counts while marks are drawn", () => {
    const markup = renderToStaticMarkup(
      <GeoMapLegend
        markEntries={[
          { color: [251, 176, 52, 255], label: "Latest known place", count: 3 },
          { color: [203, 213, 225, 255], label: "Earlier place", count: 41 },
        ]}
      />,
    );
    expect(markup).toContain("Latest known place");
    expect(markup).toContain("Earlier place");
    expect(markup).toContain(">41<");
    expect(renderToStaticMarkup(<GeoMapLegend markEntries={[]} />)).toBe("");
  });
});
