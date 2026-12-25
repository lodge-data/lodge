import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { NetworkGraphBottomControls } from "./NetworkGraphBottomControls";

const TIMELINE = {
  domainStart: Date.UTC(2020, 6, 1) / 1000,
  domainEnd: Date.UTC(2026, 6, 1) / 1000,
  value: null,
  onChange: vi.fn(),
  activeEdgeCount: 12,
  totalTimedEdgeCount: 12,
};

const GEOGRAPHIC = {
  selection: {
    startEpochSeconds: 1_700_000_000,
    endEpochSeconds: 1_700_003_600,
    playheadEpochSeconds: 1_700_001_800,
    rate: 60 as const,
  },
  playing: false,
  live: true,
  bufferedLiveUpdates: 0,
  liveRevision: 0,
  simulation: null,
  getPersistedSelection: vi.fn(() => ({})),
  setPlayhead: vi.fn(),
  setRate: vi.fn(),
  setCustomWindow: vi.fn(() => true),
  selectRecentWindow: vi.fn(),
  resetWindow: vi.fn(),
  advanceLiveWindow: vi.fn(),
  goLive: vi.fn(),
  enterSimulation: vi.fn(),
  exitSimulation: vi.fn(),
  acceptLiveUpdate: vi.fn(() => true),
  restart: vi.fn(),
  togglePlayback: vi.fn(),
  restore: vi.fn(() => true),
};

const INCIDENTS = {
  alerts: [],
  off_map: [],
  total: 0,
  truncated: false,
  cap: 500,
  loading: false,
  failed: false,
  refresh: vi.fn(),
};

const INCIDENT_PROPS = {
  incidents: INCIDENTS,
  onSelectIncident: vi.fn(),
  contextEvents: [],
  contextEventsLoading: false,
  contextEventsFailed: false,
  contextEventsIncomplete: false,
  onSelectContextEvent: vi.fn(),
  liveStatus: "live" as const,
  timelineCollapsed: false,
  onTimelineCollapsedChange: vi.fn(),
};

const RELATIONAL = {
  asOfEpochSeconds: TIMELINE.value,
  setAsOfEpochSeconds: TIMELINE.onChange,
  validTimeDomain: [TIMELINE.domainStart, TIMELINE.domainEnd] as [
    number,
    number,
  ],
  scrubberRenderable: true,
  activeEdgeCount: TIMELINE.activeEdgeCount,
  totalTimedEdgeCount: TIMELINE.totalTimedEdgeCount,
};

describe("NetworkGraphBottomControls", () => {
  it("docks the timeline over the canvas", () => {
    const markup = renderToStaticMarkup(
      <NetworkGraphBottomControls
        relational={RELATIONAL}
        geographic={GEOGRAPHIC}
        geographicView={false}
        {...INCIDENT_PROPS}
      />,
    );

    expect(markup).toContain("network-timeline-scrubber");
    expect(markup).toContain("absolute bottom-3 left-3");
    expect(markup).toContain(
      "right:calc(0.75rem + var(--network-inspector-width, 0px))",
    );
  });

  it("keeps the colour key out of the canvas dock", () => {
    const markup = renderToStaticMarkup(
      <NetworkGraphBottomControls
        relational={RELATIONAL}
        geographic={GEOGRAPHIC}
        geographicView={false}
        {...INCIDENT_PROPS}
      />,
    );

    expect(markup).not.toContain("network-graph-legend");
    expect(markup).not.toContain("Show isolated nodes");
  });

  it("renders nothing when the graph has no valid-time domain", () => {
    const markup = renderToStaticMarkup(
      <NetworkGraphBottomControls
        relational={{
          ...RELATIONAL,
          validTimeDomain: null,
          scrubberRenderable: false,
        }}
        geographic={GEOGRAPHIC}
        geographicView={false}
        {...INCIDENT_PROPS}
      />,
    );

    expect(markup).toBe("");
  });

  it("docks the geographic replay controller instead of the edge timeline", () => {
    const markup = renderToStaticMarkup(
      <NetworkGraphBottomControls
        relational={RELATIONAL}
        geographic={GEOGRAPHIC}
        geographicView
        {...INCIDENT_PROPS}
      />,
    );

    expect(markup).toContain("geo-temporal-controller");
    expect(markup).not.toContain("network-timeline-scrubber");
    expect(markup).toContain('aria-label="Play replay"');
    expect(markup).toContain('aria-label="Choose replay window"');
    expect(markup).toContain('aria-label="Collapse timeline"');
  });

  it("turns the same timeline into an explicit future simulation controller", () => {
    const markup = renderToStaticMarkup(
      <NetworkGraphBottomControls
        relational={RELATIONAL}
        geographic={{
          ...GEOGRAPHIC,
          live: false,
          simulation: {
            actionEntityId: "harbor",
            label: "Plan A",
            startEpochSeconds: GEOGRAPHIC.selection.startEpochSeconds,
            endEpochSeconds: GEOGRAPHIC.selection.endEpochSeconds,
            courses: [],
          },
        }}
        geographicView
        {...INCIDENT_PROPS}
      />,
    );

    expect(markup).toContain("Simulation · Plan A");
    expect(markup).toContain("Projected state");
    expect(markup).toContain('aria-label="Exit simulation"');
    expect(markup).not.toContain('aria-label="Choose replay window"');
  });
});
