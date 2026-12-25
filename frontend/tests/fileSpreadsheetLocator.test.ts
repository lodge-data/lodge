import { describe, it, expect } from "vitest";
import {
  buildLocatorSuffix,
  parseLocatorFromUrl,
} from "../src/modules/workspace/assetKindLocator";

describe("source spreadsheet file locators", () => {
  it("preserves CSV extraction and workbook sheet locations in asset links", () => {
    for (const locator of [
      { table_index: 0 },
      { sheet_name: "Participants", sheet_index: 0, table_index: 1 },
    ]) {
      const suffix = buildLocatorSuffix("file", locator);
      expect(suffix).not.toBe("");
      expect(parseLocatorFromUrl("file", "", suffix)).toEqual(locator);
    }
  });
});
