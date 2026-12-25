import { describe, expect, it } from "vitest";

import type {
  TabularOntologyMapping,
  TabularOntologyRelationshipProjectorStatus,
} from "./api";
import { draftFromMapping } from "./mappingDraft";

function relationshipStatus(
  target: string,
  current: string | null,
): TabularOntologyRelationshipProjectorStatus {
  return {
    projector_key: "tabular_relationship_join",
    projector_id: "rel",
    projector_label: "Relationships",
    projection_stage: "relationships",
    relationship_type: "plays_for",
    source_columns: ["team_id"],
    target_mapping_id: target,
    current_target_mapping_id: current,
    target_identity_columns: ["team_id"],
    target_entity_type: "team",
    preview_relationship_count: null,
    preview_relationship_count_is_upper_bound: true,
    stale_cleanup_scope: "rel",
    graph_diff_summary: {},
  };
}

function mappingWith(
  statuses: TabularOntologyRelationshipProjectorStatus[],
): TabularOntologyMapping {
  return {
    id: "player-mapping",
    project_id: "project",
    datatable_id: "players",
    proposal_id: null,
    version: 1,
    status: "active",
    name: "Player",
    schema_fingerprint: "fp",
    mapping_config: {
      entity_type: "player",
      identity_columns: ["player_id"],
      relationship_mappings: [
        {
          relationship_type: "plays_for",
          source_columns: ["team_id"],
          target_identity_columns: ["team_id"],
          target_mapping_id: "team-v1",
        },
      ],
    },
    approved_at: "2026-11-01T00:00:00Z",
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    projector_status: {
      relationship_projectors: statuses,
    } as TabularOntologyMapping["projector_status"],
  };
}

describe("relationship targets follow the target mapping's lineage", () => {
  it("selects the current version of a superseded target", () => {
    const draft = draftFromMapping(
      mappingWith([relationshipStatus("team-v1", "team-v2")]),
      "Players",
    );
    expect(draft.relationship_mappings[0].target_mapping_id).toBe("team-v2");
  });

  it("keeps the stored id when no active version carries it", () => {
    const draft = draftFromMapping(
      mappingWith([relationshipStatus("team-v1", null)]),
      "Players",
    );
    expect(draft.relationship_mappings[0].target_mapping_id).toBe("team-v1");
  });
});
