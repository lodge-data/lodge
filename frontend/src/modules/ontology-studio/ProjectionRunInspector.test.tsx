import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ProjectionRunDetailItem } from "@/modules/admin/ontologyProjectionRuns/types";
import { ProjectionRunOutputs } from "./ProjectionRunInspector";
const counts: ProjectionRunDetailItem["counts"] = {
  canonical_entities: 4,
  canonical_relationships: 0,
  entity_contributions: 0,
  relationship_contributions: 0,
  property_provenance: 0,
  entity_profiles: 0,
  proposals: {},
};
const metadata = {
  tabular_materialization_run_status: "completed",
  entity_count: 12,
  relationship_count: 35,
};
function render(status: string, metadata_json: Record<string, unknown>) {
  return renderToStaticMarkup(
    <ProjectionRunOutputs item={{ status, metadata_json, counts }} />,
  );
}
describe("projection output accounting", () => {
  it("separates reused processed outputs from their last physical writer", () => {
    expect(render("completed", metadata)).toMatch(
      /Processed in this run.*12.*35.*Last written by this run.*4.*0/s,
    );
  });
  it("keeps zero processed outputs distinct from missing counts", () => {
    expect(
      render("completed", {
        ...metadata,
        entity_count: 0,
        relationship_count: 0,
      }),
    ).toContain("Processed in this run");
    expect(render("completed", {})).not.toContain("Processed in this run");
  });
  it("shows final counts when completion includes errors", () => {
    expect(
      render("completed_with_errors", {
        ...metadata,
        tabular_materialization_run_status: "completed_with_errors",
      }),
    ).toContain("Processed in this run");
  });
  it("shows partial counts when the projection completed but its mapping had errors", () => {
    expect(
      render("completed", {
        ...metadata,
        tabular_materialization_run_status: "completed_with_errors",
      }),
    ).toContain("Processed in this run");
  });
  it.each(["running", "failed", "cancelled"])(
    "does not present stale metadata as final for %s",
    (status) => {
      expect(render(status, metadata)).not.toContain("Processed in this run");
    },
  );
  it.each([
    "12",
    -1,
    1.5,
    Number.NaN,
    Number.POSITIVE_INFINITY,
    Number.MAX_SAFE_INTEGER + 1,
  ])("rejects invalid processed count %s", (entity_count) => {
    expect(render("completed", { ...metadata, entity_count })).not.toContain(
      "Processed in this run",
    );
  });
});
