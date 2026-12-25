import { describe, expect, it } from "vitest";

import { clickthroughFor } from "./routing";

describe("clickthroughFor", () => {
  it("opens a failing persona check on its project's persona checks tab", () => {
    expect(
      clickthroughFor({
        verb: "access.check_failed",
        payload: { violations: 1, drifted: 0 },
        asset_kind: null,
        asset_id: null,
        project_id: "p 1",
      }),
    ).toBe("/admin/access-control?project=p%201&tab=persona-checks");
  });

  it("does not guess a destination for a persona check without a project", () => {
    expect(
      clickthroughFor({
        verb: "access.check_failed",
        payload: {},
        asset_kind: null,
        asset_id: null,
        project_id: null,
      }),
    ).toBeNull();
  });
});
