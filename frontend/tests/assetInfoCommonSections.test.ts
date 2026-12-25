import { describe, expect, it } from "vitest";

import {
  assetInfoCommonSectionIds,
  type AssetInfoSectionId,
} from "../src/modules/asset-info/AssetInfoCommonSectionRegistry";
import type { AssetKind } from "../src/modules/workspace/api";
import { formatAssetLabel } from "../src/modules/workspace/format";

const commonSections = [
  "lineage",
  "citations",
  "notes",
  "customFields",
  "quality",
  "terms",
  "activity",
] satisfies AssetInfoSectionId[];

const sharedInfoPageKinds = [
  "entity",
  "datatable",
  "document",
  "document_workspace",
  "network_workspace",
  "published_dataset",
  "transform",
  "spreadsheet_workspace",
  "model",
] satisfies AssetKind[];

describe("asset info common sections", () => {
  it("registry-enforces the shared info page sections for visible asset kinds", () => {
    for (const kind of sharedInfoPageKinds) {
      expect(assetInfoCommonSectionIds(kind)).toEqual(commonSections);
    }
  });

  it("formats unresolved asset references without exposing ids", () => {
    expect(
      formatAssetLabel(
        null,
        "document",
        "22222222-2222-4222-8222-222222222222",
      ),
    ).toBe("Unnamed document");
  });
});
