import { describe, expect, it } from "vitest";
import {
  AppTimingAggregator,
  MAX_LAST_MARKS,
  MAX_ROUTES,
  MAX_SCREENS,
  screenLabel,
} from "./appTimingAggregator";
import {
  HISTOGRAM_BOUNDS_MS,
  HISTOGRAM_LEN,
  histogramIndex,
  wholeMilliseconds,
} from "./appTimingHistogram";
import { appRouteTemplate } from "./appTimingRoute";

const ID = "a0000105-0000-4000-9000-000000000105";

describe("route templates", () => {
  it.each([
    ["/ontology/entities/page", "/ontology/entities/page"],
    [`/ontology/entities/${ID}`, "/ontology/entities/:id"],
    [`/ontology/entities/${ID}/relationships`, "/ontology/entities/:id/relationships"],
    [
      `/ontology/entities/${ID}/timeseries/goals_per_game`,
      "/ontology/entities/:id/timeseries/:property",
    ],
    [`/assets/entity/${ID}/avatar`, "/assets/:kind/:id/avatar"],
    ["/projects/current/ontology/effective", "/projects/:project/ontology/effective"],
    [`/projects/${ID}/files/${ID}/content`, "/projects/:id/files/:id/content"],
    [`/documents/${ID}/pages/12`, "/documents/:id/pages/:id"],
  ])("replaces path parameters in %s", (path, expected) => {
    expect(appRouteTemplate(path)).toBe(expected);
  });

  it("drops query strings and fragments", () => {
    expect(appRouteTemplate("/ontology/entities/page?q=jordan%20smith&id=42#top")).toBe(
      "/ontology/entities/page",
    );
    expect(appRouteTemplate(`/network/search?q=${ID}`)).toBe("/network/search");
  });

  it("never lets a free-form segment through", () => {
    expect(appRouteTemplate("/ontology/entities/Jordan Smith")).toBe(
      "/ontology/entities/:param",
    );
    expect(appRouteTemplate("/search/jordan.smith@example.com")).toBe(
      "/search/:param",
    );
  });
});

describe("histogram", () => {
  it("places a value in the first bucket whose bound holds it", () => {
    expect(histogramIndex(0)).toBe(0);
    expect(histogramIndex(5)).toBe(0);
    expect(histogramIndex(6)).toBe(1);
    expect(histogramIndex(40_960)).toBe(HISTOGRAM_BOUNDS_MS.length - 1);
    expect(histogramIndex(40_961)).toBe(HISTOGRAM_BOUNDS_MS.length);
    expect(HISTOGRAM_LEN).toBe(HISTOGRAM_BOUNDS_MS.length + 1);
  });

  it("rejects durations that are not measurements", () => {
    expect(wholeMilliseconds(Number.NaN)).toBeNull();
    expect(wholeMilliseconds(-1)).toBeNull();
    expect(wholeMilliseconds("12")).toBeNull();
    expect(wholeMilliseconds(12.6)).toBe(13);
  });
});

describe("aggregation", () => {
  const sample = (over: Record<string, unknown> = {}) => ({
    route: "GET /ontology/entities/:id",
    status: 200,
    wallMs: 30,
    serverMs: 12,
    bytes: 1_000,
    ...over,
  });

  it("counts per route with histograms, maxima, bytes, errors and retries", () => {
    const aggregator = new AppTimingAggregator();
    aggregator.recordRequest(sample());
    aggregator.recordRequest(sample({ wallMs: 700, serverMs: null, bytes: 500 }));
    aggregator.recordRequest(sample({ status: 503, retried: true }));
    aggregator.recordRequest(sample({ status: 0, wallMs: 2 }));

    const report = aggregator.drain();
    const route = report?.routes["GET /ontology/entities/:id"];
    expect(route).toMatchObject({
      count: 4,
      errors: 2,
      throttled: 1,
      retried: 1,
      bytes: 3_500,
      wall_max_ms: 700,
      server_count: 3,
      server_max_ms: 12,
    });
    expect(route?.wall_ms.reduce((a, b) => a + b)).toBe(4);
    expect(route?.wall_ms[histogramIndex(700)]).toBe(1);
    expect(route?.server_ms.reduce((a, b) => a + b)).toBe(3);
  });

  it("drains disjoint slices and reports nothing when idle", () => {
    const aggregator = new AppTimingAggregator();
    expect(aggregator.drain()).toBeNull();
    aggregator.recordRequest(sample());
    expect(aggregator.drain()?.routes).toBeDefined();
    expect(aggregator.drain()).toBeNull();
  });

  it("ignores samples that are not measurements", () => {
    const aggregator = new AppTimingAggregator();
    aggregator.recordRequest(sample({ wallMs: Number.NaN }));
    aggregator.recordRequest(sample({ wallMs: -5 }));
    expect(aggregator.drain()).toBeNull();
  });

  it("folds routes past the cap into one overflow route and keeps the report bounded", () => {
    const aggregator = new AppTimingAggregator();
    for (let index = 0; index < MAX_ROUTES * 3; index += 1) {
      aggregator.recordRequest(sample({ route: `GET /r/${"a".repeat(index % 20)}b${index}` }));
    }
    const report = aggregator.drain();
    expect(Object.keys(report?.routes ?? {}).length).toBeLessThanOrEqual(MAX_ROUTES);
    expect(report?.routes["RPC other"].count).toBeGreaterThan(0);
    const total = Object.values(report?.routes ?? {}).reduce((sum, r) => sum + r.count, 0);
    expect(total).toBe(MAX_ROUTES * 3);
    expect(JSON.stringify(report).length).toBeLessThan(48 * 1024);
  });

  it("refuses a route that is not a template", () => {
    const aggregator = new AppTimingAggregator();
    aggregator.recordRequest(sample({ route: `GET /ontology/entities/${ID}?q=1` }));
    const report = aggregator.drain();
    expect(Object.keys(report?.routes ?? {})).toEqual(["RPC other"]);
  });

  it("keeps the last durations of each screen, newest last", () => {
    const aggregator = new AppTimingAggregator();
    for (let index = 1; index <= MAX_LAST_MARKS + 5; index += 1) {
      aggregator.recordScreen("Roster", index * 10);
    }
    const screen = aggregator.drain()?.screens.Roster;
    expect(screen?.count).toBe(MAX_LAST_MARKS + 5);
    expect(screen?.last).toHaveLength(MAX_LAST_MARKS);
    expect(screen?.last.at(-1)).toBe((MAX_LAST_MARKS + 5) * 10);
    expect(screen?.max_ms).toBe((MAX_LAST_MARKS + 5) * 10);
  });

  it("labels screens that are not plain labels as unnamed and caps distinct screens", () => {
    expect(screenLabel("Roster")).toBe("Roster");
    expect(screenLabel(`Roster ${ID}`)).toBe("unnamed");
    expect(screenLabel("athlete 123456789")).toBe("unnamed");
    expect(screenLabel("<b>x</b>")).toBe("unnamed");
    expect(screenLabel("x".repeat(49))).toBe("unnamed");
    expect(screenLabel(42)).toBe("unnamed");

    const aggregator = new AppTimingAggregator();
    for (let index = 0; index < MAX_SCREENS * 2; index += 1) {
      aggregator.recordScreen(`Screen ${String.fromCharCode(97 + (index % 26))}${index < 26 ? "" : "z"}`, 5);
    }
    expect(Object.keys(aggregator.drain()?.screens ?? {}).length).toBeLessThanOrEqual(MAX_SCREENS);
  });

  it("carries vitals once and long tasks as a running total of what was recorded", () => {
    const aggregator = new AppTimingAggregator();
    aggregator.recordFirstRender(320);
    aggregator.recordAppStart(90);
    aggregator.recordLongTasks(120, 2);
    const vitals = aggregator.drain()?.vitals;
    expect(vitals?.first_render?.count).toBe(1);
    expect(vitals?.app_start?.max_ms).toBe(90);
    expect(vitals).toMatchObject({ long_task_ms: 120, long_task_count: 2 });
    expect(aggregator.drain()).toBeNull();
  });

  it("holds nothing that could identify a visitor", () => {
    const aggregator = new AppTimingAggregator();
    aggregator.recordRequest(sample());
    aggregator.recordScreen("Roster", 10);
    const encoded = JSON.stringify(aggregator.drain());
    expect(encoded).not.toContain(ID);
    expect(Object.keys(JSON.parse(encoded)).sort()).toEqual(["reports", "routes", "screens", "vitals"]);
  });
});
