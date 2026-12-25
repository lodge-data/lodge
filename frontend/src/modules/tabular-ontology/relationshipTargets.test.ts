import { describe, expect, it } from "vitest";

import type { TabularOntologyMapping } from "./api";
import { relationshipTargetCandidates } from "./mappingDraftRelationships";

function mapping(
  over: Partial<TabularOntologyMapping> & {
    id: string;
    datatable_id: string;
    entity_type: string;
    status?: string;
  },
): TabularOntologyMapping {
  return {
    id: over.id,
    project_id: "p",
    datatable_id: over.datatable_id,
    version: 1,
    status: over.status ?? "active",
    name: over.entity_type,
    schema_fingerprint: "fp",
    proposal_id: null,
    approved_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    mapping_config: { entity_type: over.entity_type },
  } as unknown as TabularOntologyMapping;
}

const TABLE = "dt-1";

describe("relationshipTargetCandidates", () => {
  const recruits = mapping({ id: "m-r", datatable_id: TABLE, entity_type: "recruits" });
  const highschool = mapping({ id: "m-h", datatable_id: TABLE, entity_type: "highschool" });
  const college = mapping({ id: "m-c", datatable_id: TABLE, entity_type: "college_data_247" });
  const otherTable = mapping({ id: "m-o", datatable_id: "dt-2", entity_type: "team" });
  const draftEntityType = "recruits";

  it("includes same-table hub mappings so recruits can link to high school", () => {
    const candidates = relationshipTargetCandidates(
      [recruits, highschool, college],
      { datatableId: TABLE, draftEntityType },
    );
    const types = candidates.map((m) => String(m.mapping_config.entity_type));
    expect(types).toContain("highschool");
    expect(types).toContain("college_data_247");
  });

  it("excludes the entity currently being edited (same table + same type)", () => {
    const candidates = relationshipTargetCandidates(
      [recruits, highschool],
      { datatableId: TABLE, draftEntityType },
    );
    expect(candidates.map((m) => m.id)).not.toContain("m-r");
  });

  it("includes mappings from other tables", () => {
    const candidates = relationshipTargetCandidates([recruits, otherTable], {
      datatableId: TABLE,
      draftEntityType,
    });
    expect(candidates.map((m) => m.id)).toContain("m-o");
  });

  it("excludes inactive mappings", () => {
    const draftMapping = mapping({
      id: "m-d",
      datatable_id: TABLE,
      entity_type: "highschool",
      status: "draft",
    });
    const candidates = relationshipTargetCandidates([draftMapping], {
      datatableId: TABLE,
      draftEntityType,
    });
    expect(candidates).toHaveLength(0);
  });
});
