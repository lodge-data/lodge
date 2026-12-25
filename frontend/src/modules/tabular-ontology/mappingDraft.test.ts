import { describe, expect, it } from "vitest";

import { INTERNAL_ROW_ID_COLUMN, usesRowIdentity } from "./mappingColumns";
import {
  blankMappingDraft,
  draftFromMappingConfig,
  mappingConfigFromDraft,
  rowFilterValue,
  validateMappingDraft,
} from "./mappingDraft";

describe("row-identity fallback for ID-less tables", () => {
  const availableColumns = ["item", "amount"];

  function draftWith(identity: string[]) {
    return {
      ...blankMappingDraft("Orders"),
      display_name: "Order",
      identity_columns: identity,
    };
  }

  it("recognizes the internal row id as row identity", () => {
    expect(usesRowIdentity([INTERNAL_ROW_ID_COLUMN])).toBe(true);
    expect(usesRowIdentity(["item"])).toBe(false);
    expect(usesRowIdentity([INTERNAL_ROW_ID_COLUMN, "item"])).toBe(false);
    expect(usesRowIdentity([])).toBe(false);
  });

  it("blocks activation with no identity chosen", () => {
    const errors = validateMappingDraft(draftWith([]), availableColumns);
    expect(errors).toContain("Choose at least one identity column.");
  });

  it("accepts row identity even though __row_id is not a source column", () => {
    const errors = validateMappingDraft(
      draftWith([INTERNAL_ROW_ID_COLUMN]),
      availableColumns,
    );
    expect(errors).toHaveLength(0);
  });

  it("rejects marking row identity as globally unique", () => {
    const errors = validateMappingDraft(
      { ...draftWith([INTERNAL_ROW_ID_COLUMN]), identity_global: true },
      availableColumns,
    );
    expect(errors).toContain(
      "Row identity is unique per row and cannot merge across tables.",
    );
  });

  it("still rejects a real column that is not on the table", () => {
    const errors = validateMappingDraft(
      draftWith(["missing_col"]),
      availableColumns,
    );
    expect(errors).toContain(
      "Identity column missing_col is not on this table.",
    );
  });
});

describe("time-series shadows and row filters", () => {
  it("round-trips shadow and row_filter through the draft", () => {
    const draft = draftFromMappingConfig(
      {
        entity_type: "basketball_team",
        identity_columns: ["teamid"],
        aggregation: "time_series",
        row_filter: { isoffense: true, period: 1 },
        time_series_properties: [
          {
            property: "off_pts",
            timestamp_column: "gamedate",
            value_column: "pts",
            value_type: "number",
            shadow: "mean",
          },
          {
            property: "coach",
            timestamp_column: "gamedate",
            value_column: "coach",
            value_type: "string",
            shadow: "mean",
          },
        ],
      },
      "team_game_pbp",
    );
    expect(draft.row_filter).toEqual([
      { column: "isoffense", value: "true", original: true },
      { column: "period", value: "1", original: 1 },
    ]);
    expect(draft.time_series_properties.map((entry) => entry.shadow)).toEqual([
      "mean",
      "latest",
    ]);
    const config = mappingConfigFromDraft(draft);
    expect(config.row_filter).toEqual({ isoffense: true, period: 1 });
    expect(
      (config.time_series_properties as Array<{ shadow: string }>).map(
        (entry) => entry.shadow,
      ),
    ).toEqual(["mean", "latest"]);
  });

  it("omits an empty row filter and types its values", () => {
    const draft = { ...blankMappingDraft("t"), identity_columns: ["id"] };
    expect(mappingConfigFromDraft(draft).row_filter).toBeUndefined();
    expect(rowFilterValue(" FALSE ")).toBe(false);
    expect(rowFilterValue("42")).toBe(42);
    expect(rowFilterValue("Duke")).toBe("Duke");
  });
});
