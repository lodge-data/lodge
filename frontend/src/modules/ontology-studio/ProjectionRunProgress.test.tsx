import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  ProjectionExtractionSummary,
  ProjectionStageProgress,
} from "./ProjectionRunProgress";
function progress(details: Record<string, unknown>) {
  return renderToStaticMarkup(
    <ProjectionStageProgress
      stage={{
        stage: "extract",
        status: "running",
        message: null,
        updated_at: null,
        details,
      }}
    />,
  );
}
describe("persisted extraction progress", () => {
  it("shows the first zero and subsequent completed chunks", () => {
    expect(
      progress({ chunks_processed: 0, total_chunks: 3, entities_seen: 0 }),
    ).toContain("0 / 3 chunks processed");
    expect(
      progress({ chunks_processed: 2, total_chunks: 3, entities_seen: 17 }),
    ).toContain("17 records found");
  });
  it.each([-1, 0.5, "3", Infinity, NaN])(
    "rejects invalid counters %s",
    (value) => {
      expect(progress({ chunks_processed: value, entities_seen: value })).toBe(
        "",
      );
    },
  );
  it("explains extracted records that did not become entities", () => {
    const html = renderToStaticMarkup(
      <ProjectionExtractionSummary
        item={{
          status: "completed",
          metadata_json: {
            funnel: {
              records_extracted: 12,
              entities_bound: 0,
              entities_unbound: 12,
            },
          },
        }}
      />,
    );
    expect(html).toContain("Records extracted");
    expect(html).toContain("Unbound at extraction");
    expect(html).toContain("were not added as entities");
    expect(html).toContain("run extraction again");
  });
  it("does not invent extraction results for other projectors", () => {
    expect(
      renderToStaticMarkup(
        <ProjectionExtractionSummary
          item={{ status: "completed", metadata_json: {} }}
        />,
      ),
    ).toBe("");
  });
});
