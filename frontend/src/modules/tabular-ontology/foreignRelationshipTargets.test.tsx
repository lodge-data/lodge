// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it, vi } from "vitest";

import type { RelationshipTypeDetail } from "@/modules/ontology-studio/schemaApi";
import type { TabularOntologyMapping } from "./api";
import {
  foreignTargetGroups,
  foreignTargetMatchesLinkType,
  selectedTarget,
  soleLinkTypeFor,
  targetOptionsFor,
  type RelationshipTargetContext,
} from "./foreignRelationshipTargets";
import {
  relationshipMappingsFromConfig,
  relationshipMappingsToConfig,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";
import { RelationshipTargetSelect } from "./RelationshipTargetSelect";

const ATHLETICS = "6f1c2f0e-0000-4000-8000-000000000001";
const FINANCE = "6f1c2f0e-0000-4000-8000-000000000002";

function mapping(
  id: string,
  entityType: string,
  status = "active",
): TabularOntologyMapping {
  return {
    id,
    name: entityType,
    status,
    datatable_id: `table-${id}`,
    mapping_config: { entity_type: entityType, identity_columns: ["code"] },
  } as unknown as TabularOntologyMapping;
}

function linkType(
  name: string,
  toEntityType: string,
  toProject: string | null,
): RelationshipTypeDetail {
  return {
    id: name,
    name,
    display_name: name,
    to_entity_type: toEntityType,
    to_type_project_id: toProject,
    from_type_project_id: null,
    deprecated_at: null,
  } as unknown as RelationshipTypeDetail;
}

const local = [mapping("local-player", "player")];
const teams = mapping("ath-team", "team");
const venues = mapping("ath-venue", "venue");
const linkTypes = [
  linkType("plays_for", "team", ATHLETICS),
  linkType("coached_by", "person", null),
];

function context(): RelationshipTargetContext {
  return {
    projectId: "this-project",
    linkTypes,
    foreign: foreignTargetGroups(
      linkTypes,
      [
        { id: ATHLETICS, name: "Athletics" },
        { id: FINANCE, name: "Finance" },
      ],
      new Map([
        [ATHLETICS, [teams, venues, mapping("ath-old", "team", "archived")]],
        [FINANCE, [mapping("fin-team", "team")]],
      ]),
    ),
    projects: [{ id: ATHLETICS, name: "Athletics" }],
    readableProjects: [
      { id: ATHLETICS, name: "Athletics" },
      { id: FINANCE, name: "Finance" },
    ],
    loading: false,
    error: null,
  };
}

function entry(
  patch: Partial<RelationshipMappingDraft> = {},
): RelationshipMappingDraft {
  return {
    relationship_type: "",
    source_columns: ["team_code"],
    target_identity_columns: [],
    ...patch,
  };
}

describe("cross-project relationship targets", () => {
  it("offers only active mappings of a kind some link kind targets in that project", () => {
    expect(context().foreign).toEqual([
      { projectId: ATHLETICS, projectName: "Athletics", mappings: [teams] },
    ]);
  });

  it("offers every active mapping of a project whose link kind takes any kind", () => {
    const anyKind = [...linkTypes, linkType("mentions", "*", ATHLETICS)];
    const groups = foreignTargetGroups(
      anyKind,
      [{ id: ATHLETICS, name: "Athletics" }],
      new Map([[ATHLETICS, [teams, venues, mapping("ath-old", "team", "archived")]]]),
    );
    expect(groups).toEqual([
      { projectId: ATHLETICS, projectName: "Athletics", mappings: [teams, venues] },
    ]);
    const anyContext = { ...context(), linkTypes: anyKind, foreign: groups };
    expect(targetOptionsFor("mentions", anyContext, local)).toEqual({
      local: [],
      foreign: [
        { projectId: ATHLETICS, projectName: "Athletics", mappings: [teams, venues] },
      ],
    });
    expect(targetOptionsFor("plays_for", anyContext, local).foreign).toEqual([
      { projectId: ATHLETICS, projectName: "Athletics", mappings: [teams] },
    ]);
    // A venue has one link kind that takes it; a team has two, so none is filled.
    expect(soleLinkTypeFor(ATHLETICS, venues, anyKind)).toBe("mentions");
    expect(soleLinkTypeFor(ATHLETICS, teams, anyKind)).toBeNull();
    expect(
      foreignTargetMatchesLinkType(
        entry({
          relationship_type: "mentions",
          target_project_id: ATHLETICS,
          target_mapping_id: venues.id,
          target_entity_type: "venue",
        }),
        anyKind,
        venues,
      ),
    ).toBe(true);
    expect(
      foreignTargetMatchesLinkType(
        entry({
          relationship_type: "plays_for",
          target_project_id: ATHLETICS,
          target_mapping_id: venues.id,
        }),
        anyKind,
        venues,
      ),
    ).toBe(false);
  });

  it("narrows the choices to what the named link kind declares", () => {
    expect(targetOptionsFor("plays_for", context(), local)).toEqual({
      local: [],
      foreign: [
        { projectId: ATHLETICS, projectName: "Athletics", mappings: [teams] },
      ],
    });
    expect(targetOptionsFor("coached_by", context(), local)).toEqual({
      local,
      foreign: [],
    });
    expect(targetOptionsFor("", context(), local).foreign).toHaveLength(1);
  });

  it("fills the link kind only when exactly one targets the mapping", () => {
    expect(soleLinkTypeFor(ATHLETICS, teams, linkTypes)).toBe("plays_for");
    expect(
      soleLinkTypeFor(ATHLETICS, teams, [
        ...linkTypes,
        linkType("sponsors", "team", ATHLETICS),
      ]),
    ).toBeNull();
  });

  it("flags a cross-project row whose link kind does not declare its project", () => {
    const foreignRow = entry({
      target_project_id: ATHLETICS,
      target_mapping_id: teams.id,
    });
    expect(
      foreignTargetMatchesLinkType(
        { ...foreignRow, relationship_type: "plays_for" },
        linkTypes,
        teams,
      ),
    ).toBe(true);
    expect(
      foreignTargetMatchesLinkType(
        { ...foreignRow, relationship_type: "coached_by" },
        linkTypes,
        teams,
      ),
    ).toBe(false);
    expect(foreignTargetMatchesLinkType(entry(), linkTypes, null)).toBe(true);
    const byIdentifier = entry({
      relationship_type: "mentions",
      target_project_id: ATHLETICS,
      target_entity_type: "team",
      target_identifier_namespace: "court_metrics_team_id",
    });
    expect(
      foreignTargetMatchesLinkType(
        byIdentifier,
        [...linkTypes, linkType("mentions", "*", ATHLETICS)],
        null,
      ),
    ).toBe(true);
    expect(
      foreignTargetMatchesLinkType(
        byIdentifier,
        [...linkTypes, linkType("mentions", "person", ATHLETICS)],
        null,
      ),
    ).toBe(false);
    expect(selectedTarget(foreignRow, context(), local)).toBe(teams);
  });

  it("round-trips the target project through the stored mapping", () => {
    const [parsed] = relationshipMappingsFromConfig([
      {
        relationship_type: "plays_for",
        source_columns: ["team_code"],
        target_identity_columns: ["code"],
        target_mapping_id: teams.id,
        target_project_id: ATHLETICS,
      },
    ]);
    expect(parsed.target_project_id).toBe(ATHLETICS);
    expect(parsed.preserved).toEqual({});
    expect(relationshipMappingsToConfig([parsed])[0].target_project_id).toBe(
      ATHLETICS,
    );
    expect(
      relationshipMappingsToConfig([{ ...parsed, target_project_id: null }])[0],
    ).not.toHaveProperty("target_project_id", expect.anything());
  });
});

describe("RelationshipTargetSelect", () => {
  it("groups other projects' mappings and records the project when one is chosen", async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    const onChange = vi.fn();
    await act(async () =>
      root.render(
        <RelationshipTargetSelect
          entry={entry()}
          context={context()}
          localCandidates={local}
          disabled={false}
          onChange={onChange}
        />,
      ),
    );
    try {
      const select = host.querySelector("select")!;
      expect(
        [...select.querySelectorAll("optgroup")].map((group) => group.label),
      ).toEqual(["This project", "Athletics"]);
      await act(async () => {
        select.value = `${ATHLETICS}:${teams.id}`;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      expect(onChange).toHaveBeenCalledWith({
        target_identifier_namespace: null,
        source_record_entity_type: null,
        source_record_project_id: null,
        target_mapping_id: teams.id,
        target_project_id: ATHLETICS,
        target_identity_columns: ["code"],
        target_datatable_id: teams.datatable_id,
        target_entity_type: null,
        relationship_type: "plays_for",
      });
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
