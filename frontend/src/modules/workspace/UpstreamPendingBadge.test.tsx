import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { UpstreamPendingBadge } from "./UpstreamPendingBadge";

describe("UpstreamPendingBadge", () => {
  it("names the step that has to update first", () => {
    const markup = renderToStaticMarkup(
      <UpstreamPendingBadge
        asset={{
          staleness_pending_on: {
            kind: "datatable",
            id: "00000000-0000-0000-0000-000000000001",
            name: "Survey responses",
          },
        }}
      />,
    );
    expect(markup).toContain(">Upstream updating<");
    expect(markup).toContain("Survey responses needs to update first");
    expect(markup).toContain("sky-500");
    expect(markup).not.toContain("amber");
  });

  it("explains the wait without a name when the step is not visible", () => {
    const markup = renderToStaticMarkup(
      <UpstreamPendingBadge asset={{ staleness_pending_on: null }} />,
    );
    expect(markup).toContain("An earlier step needs to update first");
  });
});
