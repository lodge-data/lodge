import { describe, expect, it } from "vitest";

import {
  blankMappingDraft,
  draftFromMappingConfig,
  mappingConfigFromDraft,
  validateMappingDraft,
} from "./mappingDraft";
import { blankIdentifierClaim } from "./mappingDraftIdentity";

/**
 * A stored mapping_config as the backend returns it: what
 * create_tabular_ontology_mapping received plus the schema_fingerprint the
 * service stamps. Covers every identifier-claim key the backend reads and the
 * other keys the editor does not show.
 */
function storedTeamMapping(): Record<string, unknown> {
  return {
    entity_type: "basketball_team",
    display_name: "Basketball Team",
    stratum: "world",
    identity_columns: ["teamid"],
    name_column: "teamname",
    schema_fingerprint: "sha256:5d1c",
    allow_blank_identity_values: true,
    allow_no_property_mappings: true,
    property_provenance_mode: "row",
    profile_consolidation_mode: "deferred",
    semantic_fact_lifts: [{ kind: "fact", property: "conference" }],
    observation_bindings: [{ property: "elo", column: "elo" }],
    aggregation: "latest_per_identity",
    latest_recency_column: "updated_at",
    property_mappings: [
      { property: "conference", column: "conference", type: "string" },
      { property: "ncaa_code", column: "ncaa_code", type: "string" },
      { property: "elo", column: "elo", type: "number", temporal: true },
    ],
    relationship_mappings: [
      {
        relationship_type: "plays_in",
        source_columns: ["teamid"],
        target_identity_columns: ["conference_id"],
        target_mapping_id: "6b0d5c1e-1111-4a3b-9c55-000000000001",
        target_datatable_id: "6b0d5c1e-2222-4a3b-9c55-000000000002",
        target_entity_type: "conference",
        join_table_id: "6b0d5c1e-3333-4a3b-9c55-000000000003",
        join_source_columns: ["team_id"],
        join_target_columns: ["conf_id"],
        unresolved_target_policy: {
          action: "create",
          entity_type: "conference",
        },
        confidence: 0.8,
      },
    ],
    row_filter: { division: "007", archived: null },
    identity_resolution: {
      strategy: "deterministic_only",
      composite_from_identity_columns: true,
      activation_gates: { max_duplicate_block_size: 50 },
      identifier_claims: [
        {
          namespace: "court_metrics_team_id",
          column: "teamid",
          role: "entity_unique",
          confidence: 0.95,
          conflict_scope: "source_asset",
          use_as_composite_component: false,
        },
        { namespace: "ncaa_team_code", source_column: "ncaa_code" },
      ],
    },
  };
}

describe("identifier claims round trip", () => {
  it("loads every claim field the backend reads", () => {
    const draft = draftFromMappingConfig(storedTeamMapping(), "teams");
    expect(draft.identifier_claims).toEqual([
      {
        namespace: "court_metrics_team_id",
        column: "teamid",
        role: "entity_unique",
        confidence: 0.95,
        conflict_scope: "source_asset",
        use_as_composite_component: false,
      },
      {
        namespace: "ncaa_team_code",
        column: "ncaa_code",
        role: null,
        confidence: null,
        conflict_scope: null,
        use_as_composite_component: null,
      },
    ]);
    expect(draft.identity_global).toBe(false);
  });

  it("saves an unedited mapping back without dropping any field", () => {
    const stored = storedTeamMapping();
    const saved = mappingConfigFromDraft(
      draftFromMappingConfig(stored, "teams"),
    );
    const resolution = stored.identity_resolution as Record<string, unknown>;
    const claims = resolution.identifier_claims as Record<string, unknown>[];
    // ``source_column`` is the backend's alias for ``column``.
    const expected = {
      ...stored,
      identity_resolution: {
        ...resolution,
        identifier_claims: [
          claims[0],
          { namespace: "ncaa_team_code", column: "ncaa_code" },
        ],
      },
    };
    expect(JSON.parse(JSON.stringify(saved))).toEqual(expected);
  });

  it("writes an edited claim and keeps the other resolution settings", () => {
    const draft = draftFromMappingConfig(storedTeamMapping(), "teams");
    const saved = mappingConfigFromDraft({
      ...draft,
      identifier_claims: [
        { ...draft.identifier_claims[0], role: "weak_signal", confidence: 0.5 },
      ],
    });
    expect(saved.identity_resolution).toEqual({
      strategy: "deterministic_only",
      composite_from_identity_columns: true,
      activation_gates: { max_duplicate_block_size: 50 },
      identifier_claims: [
        {
          namespace: "court_metrics_team_id",
          column: "teamid",
          role: "weak_signal",
          confidence: 0.5,
          conflict_scope: "source_asset",
          use_as_composite_component: false,
        },
      ],
    });
  });

  it("removing every claim keeps the rest of identity_resolution", () => {
    const draft = draftFromMappingConfig(storedTeamMapping(), "teams");
    const saved = mappingConfigFromDraft({ ...draft, identifier_claims: [] });
    expect(saved.identity_resolution).toEqual({
      strategy: "deterministic_only",
      composite_from_identity_columns: true,
      activation_gates: { max_duplicate_block_size: 50 },
    });
  });

  it("a first claim keeps the identity-column key and normalizes the type", () => {
    const draft = {
      ...blankMappingDraft("teams"),
      identity_columns: ["teamid"],
      identifier_claims: [
        {
          ...blankIdentifierClaim("teamid"),
          namespace: " Court Metrics Team ID ",
        },
      ],
    };
    expect(mappingConfigFromDraft(draft).identity_resolution).toEqual({
      composite_from_identity_columns: true,
      identifier_claims: [
        {
          namespace: "court_metrics_team_id",
          column: "teamid",
          role: "entity_unique",
        },
      ],
    });
  });

  it("omits identity_resolution when the mapping never had one", () => {
    const draft = {
      ...blankMappingDraft("teams"),
      identity_columns: ["teamid"],
    };
    expect(mappingConfigFromDraft(draft)).not.toHaveProperty(
      "identity_resolution",
    );
  });

  it("toggles the project-wide identity without losing claims", () => {
    const draft = draftFromMappingConfig(storedTeamMapping(), "teams");
    const global = mappingConfigFromDraft({ ...draft, identity_global: true });
    const resolution = global.identity_resolution as Record<string, unknown>;
    expect(resolution.default_scope).toBe("project");
    expect(resolution.identifier_claims).toHaveLength(2);
    const reloaded = draftFromMappingConfig(global, "teams");
    expect(reloaded.identity_global).toBe(true);
    const local = mappingConfigFromDraft({
      ...reloaded,
      identity_global: false,
    });
    expect(local.identity_resolution).not.toHaveProperty("default_scope");
    expect(
      (local.identity_resolution as Record<string, unknown>).identifier_claims,
    ).toHaveLength(2);
  });
});

describe("identifier claim validation", () => {
  const columns = ["teamid", "teamname", "conference"];
  function draftWith(claims: ReturnType<typeof blankIdentifierClaim>[]) {
    return {
      ...blankMappingDraft("teams"),
      identity_columns: ["teamid"],
      property_mappings: [
        {
          property: "conference",
          column: "conference",
          type: "string" as const,
        },
      ],
      identifier_claims: claims,
    };
  }

  it("accepts claims on identity and mapped property columns", () => {
    const errors = validateMappingDraft(
      draftWith([
        {
          ...blankIdentifierClaim("teamid"),
          namespace: "court_metrics_team_id",
        },
        { ...blankIdentifierClaim("conference"), namespace: "conference_code" },
      ]),
      columns,
    );
    expect(errors).toEqual([]);
  });

  it("explains each problem the backend would reject", () => {
    const errors = validateMappingDraft(
      draftWith([
        blankIdentifierClaim(""),
        { ...blankIdentifierClaim("teamname"), namespace: "team_name_key" },
        {
          ...blankIdentifierClaim("teamid"),
          namespace: "court_metrics_team_id",
          confidence: 1.5,
        },
        {
          ...blankIdentifierClaim("conference"),
          namespace: "court_metrics_team_id",
          role: "weak_signal",
        },
      ]),
      columns,
    );
    expect(errors).toEqual([
      "ID 1 needs an ID type.",
      "ID 1 needs a column.",
      "ID 2 reads teamname. Pick it as an identity column or map it as a property first.",
      "ID 3 confidence must be between 0 and 1.",
      "ID 4 gives court_metrics_team_id a different role than an earlier row. Use one role per ID type.",
    ]);
  });
});
