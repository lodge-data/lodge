import { describe, expect, it } from "vitest";
import {
  isBookkeepingPropertyKey,
  isTechnicalPropertyKey,
  profilePropertiesForDisplay,
  sanitizePropertiesForDisplay,
} from "./propertyDisplay";

describe("asset property display filtering", () => {
  it("hides technical provenance and identity keys", () => {
    expect(isTechnicalPropertyKey("_TABULAR")).toBe(true);
    expect(isTechnicalPropertyKey("row_key")).toBe(true);
    expect(isTechnicalPropertyKey("mapping_id")).toBe(true);
    expect(isTechnicalPropertyKey("source_transaction_id")).toBe(true);
    expect(isTechnicalPropertyKey("work_title")).toBe(false);
  });

  it("removes nested technical fields while preserving readable properties", () => {
    expect(
      sanitizePropertiesForDisplay({
        _TABULAR: {
          row_key: "abc",
          mapping_id: "mapping",
          work_title: "Peptides Are Cardioprotective Drugs",
        },
        AUTHOR_POSITION: "middle",
        INSTITUTION_NAME: "Russian Academy of Sciences",
        nested: {
          source_transaction_id: "tx",
          note: "verified",
        },
      }),
    ).toEqual({
      AUTHOR_POSITION: "middle",
      INSTITUTION_NAME: "Russian Academy of Sciences",
      nested: {
        note: "verified",
      },
    });
  });

  it("tells bookkeeping names apart from names that only read as ids", () => {
    expect(isBookkeepingPropertyKey("source_mapping_id")).toBe(true);
    expect(isBookkeepingPropertyKey("_tabular")).toBe(true);
    expect(isBookkeepingPropertyKey("_identity.player_id")).toBe(true);
    expect(isBookkeepingPropertyKey("team_entity_id")).toBe(false);
    expect(isTechnicalPropertyKey("team_entity_id")).toBe(true);
  });

  it("keeps a top-level id-like property for the profile to decide on", () => {
    expect(
      profilePropertiesForDisplay({
        team_entity_id: "aaaaaaaa-0000-4000-8000-000000000001",
        source_mapping_id: "mapping",
        _tabular: { row_key: "abc" },
        details: { mapping_id: "m", note: "kept" },
      }),
    ).toEqual({
      team_entity_id: "aaaaaaaa-0000-4000-8000-000000000001",
      details: { note: "kept" },
    });
  });
});
