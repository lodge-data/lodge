import { describe, expect, it } from "vitest";

import { buildAssetPickerSearchPath } from "../src/components/shared/assetPickerSearch";

describe("buildAssetPickerSearchPath", () => {
  it("scopes picker search to the supplied project", () => {
    const path = buildAssetPickerSearchPath({
      query: "  budget  ",
      projectIdFilter: "11111111-2222-3333-4444-555555555555",
    });
    const url = new URL(path, "http://test.local");

    expect(url.pathname).toBe("/search/assets");
    expect(url.searchParams.get("q")).toBe("budget");
    expect(url.searchParams.get("project_id")).toBe(
      "11111111-2222-3333-4444-555555555555",
    );
  });

  it("preserves kind filtering without forcing project scope", () => {
    const path = buildAssetPickerSearchPath({
      query: "notes",
      kindFilter: "document",
    });
    const url = new URL(path, "http://test.local");

    expect(url.searchParams.get("kind")).toBe("document");
    expect(url.searchParams.has("project_id")).toBe(false);
  });
});
