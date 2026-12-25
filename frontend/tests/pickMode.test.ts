import { describe, expect, it } from "vitest";

import { buildPickModeSearch } from "../src/modules/lineage/usePickMode";

describe("buildPickModeSearch", () => {
  it("encodes citing id + kind + edge type into a query string", () => {
    const out = buildPickModeSearch({
      citingAsset: {
        kind: "document",
        id: "11111111-2222-3333-4444-555555555555",
      },
      edgeType: "cites",
    });
    expect(out).toContain("cite-pick=11111111-2222-3333-4444-555555555555");
    expect(out).toContain("cite-pick-kind=document");
    expect(out).toContain("cite-pick-edge-type=cites");
    expect(out.startsWith("?")).toBe(true);
  });

  it("URL-encodes asset kinds containing underscores", () => {
    const out = buildPickModeSearch({
      citingAsset: {
        kind: "spreadsheet_workspace",
        id: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
      },
      edgeType: "quotes_from",
    });
    expect(out).toContain("cite-pick-kind=spreadsheet_workspace");
    expect(out).toContain("cite-pick-edge-type=quotes_from");
  });

  it("uses standard URL param ordering — all three params present", () => {
    const out = buildPickModeSearch({
      citingAsset: {
        kind: "document_workspace",
        id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
      },
      edgeType: "evidence_for",
    });
    const params = new URLSearchParams(out.slice(1));
    expect(params.get("cite-pick")).toBe(
      "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    );
    expect(params.get("cite-pick-kind")).toBe("document_workspace");
    expect(params.get("cite-pick-edge-type")).toBe("evidence_for");
  });
});
