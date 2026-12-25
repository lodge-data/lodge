import { describe, expect, it } from "vitest";
import {
  buildDisplayFacts,
  formatOperationalFactValue,
  formatReferenceFactValue,
  humanize,
  operationalFactEntries,
  operationalFactLabel,
  referenceFactEntries,
  formatFactValue,
  geometrySummary,
} from "./entityDetailFacts";

describe("operational entity facts", () => {
  it("puts inventory and risk ahead of reference metadata", () => {
    const facts: [string, unknown][] = [
      ["avatar_attribution", { creator: "Reference" }],
      ["product_cases", 118],
      ["days_supply", 6.2],
      ["execution_role", "48-case replenishment source"],
      ["status", "ready"],
      ["synthetic", true],
    ];

    expect(operationalFactEntries(facts).map(([key]) => key)).toEqual([
      "status",
      "days_supply",
      "product_cases",
      "execution_role",
    ]);
    expect(referenceFactEntries(facts).map(([key]) => key)).toEqual([
      "avatar_attribution",
      "synthetic",
    ]);
  });

  it("makes route measurements readable", () => {
    expect(operationalFactLabel("distance_meters")).toBe("Route distance");
    expect(operationalFactLabel("driving_seconds")).toBe("Drive time");
    expect(formatOperationalFactValue("product_cases", 118)).toBe("118 cases");
    expect(formatOperationalFactValue("days_supply", 1.8)).toBe("1.8 days");
    expect(formatOperationalFactValue("distance_meters", 70885.4)).toBe(
      "70.9 km",
    );
    expect(formatOperationalFactValue("driving_seconds", 5077.9)).toBe(
      "1h 25m",
    );
    expect(
      formatOperationalFactValue("planned_route", {
        load: 48,
        stops: [{ id: "one" }, { id: "two" }],
        provider: "OSRM",
        origin: "Regional inventory hub",
        transfer_stop: "Local dispatch center",
        destination: "Priority accounts",
        geometry: { coordinates: [[-89, 43]] },
      }),
    ).toBe(
      "Regional inventory hub → Local dispatch center → Priority accounts · 48 cases · 2 stops · OSRM",
    );
  });

  it("keeps coordinates useful without survey-grade precision", () => {
    expect(formatReferenceFactValue("latitude", 42.92345678)).toBe("42.9235");
    expect(formatReferenceFactValue("longitude", -87.92345678)).toBe(
      "-87.9235",
    );
  });

  it("makes reference numbers readable: grouped, rounded, signed by their key", () => {
    expect(formatReferenceFactValue("population", 328239523)).toBe("328,239,523");
    expect(formatReferenceFactValue("gdp_per_capita_usd", 90026.5163005744)).toBe(
      "$90,026.52",
    );
    expect(formatReferenceFactValue("inflation_pct", 2.94952520485207)).toBe("2.95%");
    expect(formatReferenceFactValue("unemployment_pct", 4.198)).toBe("4.2%");
    expect(formatReferenceFactValue("gdp_musd", 21433226)).toBe("$21.4T");
    expect(formatReferenceFactValue("gini_index", 41.8)).toBe("41.8");
    expect(formatReferenceFactValue("magnitude", 4.7)).toBe("4.7");
    expect(formatReferenceFactValue("share", 0.004567)).toBe("0.00457");
    // A year or a code is a label, not a quantity.
    expect(formatReferenceFactValue("founded_year", 1998)).toBe("1998");
    expect(formatReferenceFactValue("fips_code", 12345)).toBe("12345");
  });

  it("keeps the acronyms and units in a label as a reader writes them", () => {
    expect(humanize("gdp_per_capita_usd")).toBe("GDP per capita USD");
    expect(humanize("gdp_musd")).toBe("GDP M USD");
    expect(humanize("inflation_pct")).toBe("inflation %");
    expect(humanize("iso3")).toBe("ISO3");
    expect(humanize("cii_score")).toBe("CII score");
    expect(humanize("resilience_score")).toBe("resilience score");
  });

  it("reads a list of property names the way their labels are read", () => {
    expect(
      formatReferenceFactValue("score_inputs", "gdp_per_capita, inflation_pct, gini_index"),
    ).toBe("GDP per capita, inflation %, gini index");
    expect(formatReferenceFactValue("score_inputs", "gdp_per_capita, inflation, gini")).toBe(
      "GDP per capita, inflation, gini",
    );
    expect(formatReferenceFactValue("tags", "alpha, beta")).toBe("alpha, beta");
    // A single identifier, a sentence or an id keeps its spelling.
    expect(formatReferenceFactValue("code", "us_east_1")).toBe("us_east_1");
    expect(formatReferenceFactValue("note", "Rates rose, then fell")).toBe(
      "Rates rose, then fell",
    );
  });

  it("reads the text of an HTML summary rather than showing its tags", () => {
    expect(
      formatReferenceFactValue(
        "summary",
        "<p><b>Exercise normal precautions</b> in <b>Malta</b>.</p>\n<ul>\n<li>Riptides &amp; currents.</li>\n<li>Whether you&#8217;re a first time&nbsp;traveler.</li>\n</ul>",
      ),
    ).toBe("Exercise normal precautions in Malta. Riptides & currents. Whether you\u2019re a first time traveler.");
    expect(formatReferenceFactValue("note", "a < b and c > d")).toBe("a < b and c > d");
  });

  it("renders structured string evidence as complete readable facts", () => {
    const evidence = JSON.stringify({
      method: "multi-view mask fit",
      local_bounds_m: [[-2.08, 1.24, 0.38], [-1.3, 2.44, 2.1]],
      camera: "north",
      frame: "room",
      source: "scan",
      reviewed: true,
      confidence: 0.93,
    });

    expect(formatReferenceFactValue("source_evidence", evidence)).toBe(
      "method: multi-view mask fit; local bounds m: -2.08, 1.24, 0.38, -1.3, 2.44, 2.1; camera: north; frame: room; source: scan; reviewed: Yes; confidence: 0.93",
    );
  });
});

describe("asserted facts that read as internal ids", () => {
  const teamId = "aaaaaaaa-0000-4000-8000-0123456789ab";
  const properties = {
    team_entity_id: teamId,
    source_mapping_id: "a0000133-0000-4000-8000-000000000133",
    _tabular: { row_key: "r1" },
    venue: "Larkspur Arena",
  };

  it("hides a UUID fact nobody asserted", () => {
    expect(buildDisplayFacts(properties, "Oregon note")).toEqual([
      ["venue", "Larkspur Arena"],
    ]);
  });

  it("shows a UUID fact a source asserted, but never a bookkeeping name", () => {
    const asserted = new Set(["team_entity_id", "source_mapping_id", "_tabular"]);
    expect(buildDisplayFacts(properties, "Oregon note", asserted)).toEqual([
      ["team_entity_id", teamId],
      ["venue", "Larkspur Arena"],
    ]);
  });
});

describe("geometry facts", () => {
  it("reads a WKT polygon as its kind and size, not its coordinates", () => {
    const wkt =
      "POLYGON ((-77.57 37.14, -77.572 37.147, -77.571 37.148, -77.57 37.14))";
    expect(geometrySummary(wkt)).toBe("Polygon, 4 points");
    expect(formatFactValue(wkt)).toBe("Polygon, 4 points");
    expect(formatReferenceFactValue("geometry", wkt)).toBe("Polygon, 4 points");
  });

  it("reads WKT lines, multipolygons and points", () => {
    expect(geometrySummary("LINESTRING (0 0, 1 1, 2 2)")).toBe("Line, 3 points");
    expect(
      geometrySummary("MULTIPOLYGON (((0 0, 1 0, 1 1, 0 0)), ((2 2, 3 2, 3 3, 2 2)))"),
    ).toBe("Polygons, 8 points");
    expect(geometrySummary("SRID=4326;POINT (-77.5 37.1)")).toBe("Point");
    expect(geometrySummary("POINT Z (1 2 3)")).toBe("Point");
  });

  it("reads GeoJSON geometry objects and strings, with their parts", () => {
    const multi = {
      type: "MultiPolygon",
      coordinates: [
        [[[0, 0], [1, 0], [1, 1], [0, 0]]],
        [[[2, 2], [3, 2], [3, 3], [2, 2]]],
      ],
    };
    expect(geometrySummary(multi)).toBe("Polygons, 2 parts, 8 points");
    expect(geometrySummary(JSON.stringify(multi))).toBe("Polygons, 2 parts, 8 points");
    expect(formatFactValue(JSON.stringify(multi))).toBe("Polygons, 2 parts, 8 points");
  });

  it("leaves text that only mentions a shape as written", () => {
    expect(geometrySummary("Polygon of the east bay")).toBeNull();
    expect(geometrySummary({ type: "Polygon" })).toBeNull();
    expect(geometrySummary(42)).toBeNull();
    expect(formatFactValue("Polygon of the east bay")).toBe("Polygon of the east bay");
  });
});
