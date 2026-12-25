import { describe, expect, it } from "vitest";

import { draftFromMappingConfig, mappingConfigFromDraft } from "./mappingDraft";

describe("temporal relationship mapping draft", () => {
  it("round-trips relationship validity columns", () => {
    const draft = draftFromMappingConfig(
      {
        entity_type: "person",
        display_name: "Person",
        identity_columns: ["person_id"],
        relationship_mappings: [
          {
            relationship_type: "works_for",
            source_columns: ["company_id"],
            target_identity_columns: ["company_id"],
            target_mapping_id: "target-mapping",
            valid_from_column: "started_at",
            valid_to_column: "ended_at",
          },
        ],
      },
      "People",
    );

    expect(draft.relationship_mappings[0]).toMatchObject({
      valid_from_column: "started_at",
      valid_to_column: "ended_at",
    });
    expect(mappingConfigFromDraft(draft).relationship_mappings).toEqual([
      expect.objectContaining({
        valid_from_column: "started_at",
        valid_to_column: "ended_at",
      }),
    ]);
  });
});

it("retains unknown dates when editing a repaired mapping", () => {
  const draft = draftFromMappingConfig(
    {
      entity_type: "person",
      display_name: "Person",
      identity_columns: ["id"],
      relationship_mappings: [
        {
          relationship_type: "affiliation",
          source_columns: ["team"],
          target_identity_columns: ["id"],
          target_mapping_id: "teams",
          valid_time_mode: "undated",
        },
      ],
    },
    "People",
  );
  expect(mappingConfigFromDraft(draft).relationship_mappings).toEqual([
    expect.objectContaining({ valid_time_mode: "undated" }),
  ]);
});

it("round-trips a fixed valid-from date and drops a blank one", () => {
  const draft = draftFromMappingConfig(
    {
      entity_type: "player",
      display_name: "Player",
      identity_columns: ["player_id"],
      relationship_mappings: [
        {
          relationship_type: "member_of",
          source_columns: ["team_id"],
          target_identity_columns: ["team_id"],
          target_mapping_id: "teams",
          valid_from_date: "2025-08-01",
          valid_to_column: "left_on",
        },
      ],
    },
    "Roster",
  );
  expect(draft.relationship_mappings[0]).toMatchObject({
    valid_from_date: "2025-08-01",
    valid_from_column: null,
    valid_to_column: "left_on",
  });

  const [saved] = mappingConfigFromDraft(draft).relationship_mappings as Array<
    Record<string, unknown>
  >;
  expect(saved).toMatchObject({
    valid_from_date: "2025-08-01",
    valid_to_column: "left_on",
  });
  expect(saved.valid_from_column).toBeUndefined();
  expect(saved.valid_to_date).toBeUndefined();

  draft.relationship_mappings[0].valid_from_date = "  ";
  const [cleared] = mappingConfigFromDraft(draft).relationship_mappings as Array<
    Record<string, unknown>
  >;
  expect(cleared.valid_from_date).toBeUndefined();
});
