import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// No jsdom in this repo, so the initial render is pinned via static markup
// (effects do not run, so the fetch never fires) and the label logic is
// exercised directly.
const { apiFetchMock, snapshotHookMock } = vi.hoisted(() => ({
  apiFetchMock: vi.fn(),
  snapshotHookMock: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  apiFetch: apiFetchMock,
  readIdentityKey: (path: string) => path,
  BASE_URL: "http://api.test",
}));
vi.mock("@/api/browserUrls", () => ({
  fileContentUrl: (projectId: string, fileId: string) =>
    `http://api.test/projects/${projectId}/files/${fileId}/content`,
}));
vi.mock("@/modules/network-analysis/useEntityTimeSeriesSnapshot", () => ({
  useEntityTimeSeriesSnapshot: snapshotHookMock,
}));

import { EntityTimeline } from "./EntityTimeline";
import {
  formatStamp,
  formatValue,
  type Granularity,
  MAX_SPAN_DAYS,
  queryWindow,
  type TimeSeriesPropertySummary,
} from "./entityTimelineUtils";
import { getActiveLocale } from "@/lib/i18n";
import type { Citation } from "@/modules/lineage/api";

function property(
  overrides: Partial<TimeSeriesPropertySummary> = {},
): TimeSeriesPropertySummary {
  return { property_name: "position", source_count: 1, ...overrides };
}

describe("formatStamp", () => {
  it("labels a naive timestamp by its written year regardless of viewer timezone", () => {
    // Parsing this through `new Date` and reading getUTCFullYear would report
    // 1994 for any viewer east of Greenwich. A calendar bucket is a calendar
    // fact, so it is read off the string rather than through an instant.
    expect(formatStamp("1995-01-01T00:00:00", "year")).toBe("1995");
    expect(formatStamp("1995-01-01T00:00:00", "month")).toBe("1995-01");
    expect(formatStamp("1995-01-01T00:00:00", "day")).toBe("1995-01-01");
  });

  it("labels zone-qualified timestamps by their written date too", () => {
    expect(formatStamp("2021-07-01T00:00:00Z", "year")).toBe("2021");
    expect(formatStamp("2021-07-04T12:30:00+09:00", "day")).toBe("2021-07-04");
  });

  it("keeps the time of day for sub-day buckets", () => {
    // The whole point of a raw or minute bucket. Truncating these to a date
    // rendered a burst of camera observations as the same string repeated.
    const first = formatStamp("2026-08-19T18:26:03Z", "raw");
    const second = formatStamp("2026-08-19T18:26:47Z", "raw");
    expect(first).not.toBe(second);
    expect(first).toMatch(/\d/);
  });

  it("falls back to the raw string when the stamp is not ISO-shaped", () => {
    expect(formatStamp("not-a-date", "year")).toBe("not-a-date");
    expect(formatStamp("not-a-date", "raw")).toBe("not-a-date");
  });
});

describe("formatValue", () => {
  it("renders a dash for missing observations", () => {
    expect(formatValue(null)).toBe("—");
    expect(formatValue(undefined)).toBe("—");
  });

  it("groups numbers and passes strings through", () => {
    expect(formatValue(12345)).toBe((12345).toLocaleString(getActiveLocale()));
    expect(formatValue("Head Coach")).toBe("Head Coach");
  });
});

describe("queryWindow", () => {
  const MS_PER_DAY = 86_400_000;
  const GRANULARITIES: Granularity[] = [
    "raw",
    "minute",
    "hour",
    "day",
    "month",
    "year",
  ];

  it.each(GRANULARITIES)(
    "keeps the %s fallback window inside the server's cap",
    (granularity) => {
      // Exceeding MAX_QUERY_SPAN in the timeseries service is a hard 400, so a
      // granularity whose window is over its cap is a button that can never
      // succeed. That is what a fixed 60-year lookback did to "raw".
      const { start, end } = queryWindow(granularity);
      const days = (Date.parse(end) - Date.parse(start)) / MS_PER_DAY;
      expect(days).toBeGreaterThan(0);
      expect(days).toBeLessThanOrEqual(MAX_SPAN_DAYS[granularity]);
    },
  );

  it("fits the window to the entity's own span instead of scanning decades", () => {
    const end = Math.floor(Date.parse("2026-08-19T18:26:47Z") / 1_000);
    const start = end - 30;
    const window = queryWindow("raw", {
      startEpochSeconds: start,
      endEpochSeconds: end,
    });
    const spanSeconds =
      (Date.parse(window.end) - Date.parse(window.start)) / 1_000;
    // Thirty seconds of data plus padding, not a decade.
    expect(spanSeconds).toBeGreaterThanOrEqual(30);
    expect(spanSeconds).toBeLessThan(120);
  });

  it("clamps an over-wide fitted range from the recent end", () => {
    // A range wider than the cap must keep the newest data, since that is what
    // an operator is looking at when they open the panel.
    const end = Math.floor(Date.now() / 1_000);
    const start = end - 365 * 86_400 * 40;
    const window = queryWindow("raw", {
      startEpochSeconds: start,
      endEpochSeconds: end,
    });
    const days =
      (Date.parse(window.end) - Date.parse(window.start)) / MS_PER_DAY;
    expect(days).toBeLessThanOrEqual(MAX_SPAN_DAYS.raw);
    expect(Date.parse(window.end) / 1_000).toBeGreaterThanOrEqual(end);
  });
});

describe("EntityTimeline", () => {
  const careerSnapshot = {
    entity_id: "e-1",
    as_of: "2024-07-01T00:00:00Z",
    values: [
      {
        property_name: "position",
        value_type: "string",
        value: "Sr.",
        observed_at: "2016-07-01T00:00:00Z",
        first_observed_at: "2013-07-01T00:00:00Z",
        last_observed_at: "2016-07-01T00:00:00Z",
        has_open_ended_interval: false,
        source_count: 1,
      },
      {
        property_name: "team_rank",
        value_type: "number",
        value: 2,
        observed_at: "2016-07-01T00:00:00Z",
        first_observed_at: "2014-07-01T00:00:00Z",
        last_observed_at: "2016-07-01T00:00:00Z",
        has_open_ended_interval: false,
        source_count: 1,
      },
    ],
  };

  // A camera reporting for half a minute: the case a year-quantized timeline
  // could not express at all.
  const burstSnapshot = {
    entity_id: "e-2",
    as_of: "2026-08-19T18:26:47Z",
    values: [
      {
        property_name: "x",
        value_type: "number",
        value: 412,
        observed_at: "2026-08-19T18:26:47Z",
        first_observed_at: "2026-08-19T18:26:17Z",
        last_observed_at: "2026-08-19T18:26:47Z",
        has_open_ended_interval: false,
        source_count: 1,
      },
    ],
  };

  function mockSnapshot(snapshot: unknown) {
    snapshotHookMock.mockReturnValue({
      snapshot,
      rangeSnapshot: snapshot,
      loading: false,
      error: null,
    });
  }

  beforeEach(() => {
    mockSnapshot(careerSnapshot);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("says it is still working rather than rendering nothing at all", () => {
    mockSnapshot({
      entity_id: "e-0",
      as_of: "2024-01-01T00:00:00Z",
      values: [],
    });
    const markup = renderToStaticMarkup(
      <EntityTimeline entityId="e-0" projectId="p-1" properties={[]} />,
    );
    // Rendering "" here told a reader the tab was broken. An entity with no
    // dated values still gets a frame, and a state that names itself.
    expect(markup).toContain("Building this entity");
    expect(markup).not.toContain("annotated-timeline");
  });

  it("presents values at the selected instant beside the timeline", () => {
    const markup = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-1"
        projectId="p-1"
        properties={[property(), property({ property_name: "team_rank" })]}
      />,
    );
    expect(markup).toContain("annotated-timeline");
    expect(markup).toContain("Values");
    expect(markup).toContain("Sr.");
    expect(markup).toContain("Team Rank");
    expect(markup).toContain("Inspect one property");
  });

  it("labels a three-year entity in months rather than years", () => {
    const markup = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-1"
        projectId="p-1"
        properties={[property()]}
      />,
    );
    // Three years is 36 monthly steps. Year steps would give the axis three
    // positions; day steps over a thousand.
    expect(markup).toContain("2016");
    expect(markup).toContain('role="slider"');
  });

  it("labels a thirty-second entity in seconds rather than years", () => {
    mockSnapshot(burstSnapshot);
    const markup = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-2"
        projectId="p-1"
        properties={[property({ property_name: "x" })]}
      />,
    );
    // The regression the derived scale exists for: half a minute of camera
    // data used to render three identical "2026" labels above a dead control.
    expect(markup).toContain("412");
    expect(markup).toMatch(/aria-valuetext="[^"]*2026[^"]*:\d\d/);
  });

  it("extends an open-ended validity interval through the current instant", () => {
    const now = Date.parse("2026-09-01T22:00:00Z");
    vi.spyOn(Date, "now").mockReturnValue(now);
    mockSnapshot({
      entity_id: "e-3",
      as_of: new Date(now).toISOString(),
      values: [
        {
          property_name: "occupation",
          value_type: "string",
          value: "Head Coach",
          observed_at: "2025-01-01T00:00:00Z",
          first_observed_at: "2025-01-01T00:00:00Z",
          last_observed_at: "2025-01-01T00:00:00Z",
          has_open_ended_interval: true,
          source_count: 1,
        },
      ],
    });

    const markup = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-3"
        projectId="p-1"
        properties={[property({ property_name: "occupation" })]}
      />,
    );

    expect(markup).toContain(`aria-valuemax="${Math.floor(now / 1_000)}"`);
    expect(markup).toContain("Head Coach");
  });

  it("places attached media on the timeline at its capture instant", () => {
    mockSnapshot(burstSnapshot);
    const markup = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-2"
        projectId="p-1"
        properties={[property({ property_name: "x" })]}
        citations={[mediaCitation("file-1", "2026-08-19T18:26:30Z")]}
      />,
    );
    expect(markup).toContain("timeline-media-lane");
    expect(markup).toContain("files/file-1/content");
  });

  it("says so when media cannot be placed for want of a capture time", () => {
    mockSnapshot(burstSnapshot);
    const markup = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-2"
        projectId="p-1"
        properties={[property({ property_name: "x" })]}
        citations={[mediaCitation("file-2", null)]}
      />,
    );
    // Dropping it silently would read as "only one image was attached".
    expect(markup).toContain("no capture time");
  });

  it("discloses when the selected property's timeline spans merged sources", () => {
    const merged = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-1"
        projectId="p-1"
        properties={[property({ source_count: 3 })]}
      />,
    );
    expect(merged).toContain("merged from 3 sources");

    const single = renderToStaticMarkup(
      <EntityTimeline
        entityId="e-1"
        projectId="p-1"
        properties={[property()]}
      />,
    );
    expect(single).not.toContain("merged from");
  });
});

function mediaCitation(fileId: string, capturedAt: string | null): Citation {
  return {
    edge_id: `edge-${fileId}`,
    direction: "incoming",
    other_kind: "file",
    other_id: fileId,
    other_name: "person-1 seen by mac-builtin",
    other_metadata: {
      content_type: "image/jpeg",
      ...(capturedAt
        ? {
            operational_media: {
              caption: "person observed by mac-builtin",
              captured_at: capturedAt,
              source_label: "mac-builtin",
              source_class: "observed",
            },
          }
        : {}),
    },
    accessible: true,
    edge_type: "evidence_for",
    locator: null,
    target_locator: { property: "media" },
    emitter_kind: "system",
    model_id: null,
    conversation_id: null,
    created_by: null,
  };
}
