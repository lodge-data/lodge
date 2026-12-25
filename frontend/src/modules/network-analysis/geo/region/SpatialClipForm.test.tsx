import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/api/client";
import { SpatialClipForm } from "./SpatialClipForm";
import { clipErrorMessage } from "./spatialClipApi";

const POLYGON = {
  type: "Polygon" as const,
  coordinates: [
    [
      [-105.2, 39.6],
      [-104.8, 39.6],
      [-104.8, 39.9],
      [-105.2, 39.6],
    ] as [number, number][],
  ],
};

describe("clipErrorMessage", () => {
  it("says an over-cap clip created nothing", () => {
    // 413 is the one failure whose recovery is a different region rather than
    // a retry, and the server materializes no table before raising it.
    const message = clipErrorMessage(
      new ApiRequestError({
        status: 413,
        message: "Request Entity Too Large",
        detail: "spatial clip matched more than 2000000 rows; narrow the region",
      }),
    );

    expect(message).toContain("narrow the region");
    expect(message).toContain("Nothing was created");
  });

  it("does not present a role or branch denial as a missing table alone", () => {
    const message = clipErrorMessage(
      new ApiRequestError({ status: 404, message: "Not Found", detail: "Table not found" }),
    );

    expect(message).toBe("That table is no longer available to clip in this project.");
  });

  it("passes a policy refusal through verbatim", () => {
    const message = clipErrorMessage(
      new ApiRequestError({
        status: 403,
        message: "Forbidden",
        detail: "IRB protocol is not active",
      }),
    );

    expect(message).toBe("IRB protocol is not active");
  });

  it("names an unavailable geometry stack rather than saying 'failed'", () => {
    const message = clipErrorMessage(
      new ApiRequestError({ status: 503, message: "Service Unavailable" }),
    );

    expect(message).toContain("unavailable on this server");
  });
});

describe("SpatialClipForm", () => {
  it("opens on the target lookup rather than an empty picker", () => {
    const markup = renderToStaticMarkup(
      <SpatialClipForm
        projectId="11111111-1111-1111-1111-111111111111"
        polygon={POLYGON}
        zoneName="North yard"
      />,
    );

    expect(markup).toContain('data-testid="geo-clip-loading"');
    expect(markup).not.toContain('data-testid="geo-clip-form"');
  });
});
