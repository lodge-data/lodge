import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { NetworkTimelineScrubber } from "./NetworkTimelineScrubber";

describe("NetworkTimelineScrubber", () => {
  it("shows the selected year, domain, and active link count", () => {
    const markup = renderToStaticMarkup(
      <NetworkTimelineScrubber
        domainStart={Date.UTC(2013, 6, 1) / 1000}
        domainEnd={Date.UTC(2026, 6, 1) / 1000}
        value={Date.UTC(2021, 6, 1) / 1000}
        onChange={vi.fn()}
        activeEdgeCount={63}
        totalTimedEdgeCount={468}
      />,
    );

    expect(markup).toContain("Timeline");
    expect(markup).toContain(">2021<");
    expect(markup).toContain("63");
    expect(markup).toContain("468");
    expect(markup).toContain("links active");
    expect(markup).toContain(">2013<");
    expect(markup).toContain(">2026<");
    expect(markup).toContain('aria-label="Previous year"');
    expect(markup).toContain('aria-label="Next year"');
  });

  it("labels the unfiltered state as all recorded time", () => {
    const markup = renderToStaticMarkup(
      <NetworkTimelineScrubber
        domainStart={Date.UTC(2013, 6, 1) / 1000}
        domainEnd={Date.UTC(2026, 6, 1) / 1000}
        value={null}
        onChange={vi.fn()}
        activeEdgeCount={468}
        totalTimedEdgeCount={468}
      />,
    );

    expect(markup).toContain("All recorded time");
    expect(markup).toContain('aria-pressed="true"');
  });
});
