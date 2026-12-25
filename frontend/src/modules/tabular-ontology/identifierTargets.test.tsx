// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import type { RelationshipTypeDetail } from "@/modules/ontology-studio/schemaApi";
import type { TabularOntologyMapping } from "./api";
import type { RelationshipTargetContext } from "./foreignRelationshipTargets";
import { IdentifierTargetFields } from "./IdentifierTargetFields";
import {
  identifierKindOptions,
  identifierProjectOptions,
  identifierTargetPatch,
  listIdentifierTargetNamespaces,
  soleLinkTypeForKind,
} from "./identifierTargets";
import {
  isIdentifierTarget,
  relationshipMappingsFromConfig,
  relationshipMappingsToConfig,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";
import {
  IDENTIFIER_TARGET_VALUE,
  RelationshipTargetSelect,
} from "./RelationshipTargetSelect";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

const OWNER = "6f1c2f0e-0000-4000-8000-0000000000aa";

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

function mapping(id: string, entityType: string): TabularOntologyMapping {
  return {
    id,
    name: entityType,
    status: "active",
    datatable_id: `table-${id}`,
    mapping_config: { entity_type: entityType, identity_columns: ["key"] },
  } as unknown as TabularOntologyMapping;
}

const linkTypes = [
  linkType("played_for", "team", null),
  linkType("works_for", "team", OWNER),
];
const local = [mapping("teams", "team"), mapping("venues", "venue")];

function context(): RelationshipTargetContext {
  return {
    projectId: "this-project",
    linkTypes,
    foreign: [],
    projects: [{ id: OWNER, name: "AcmeStats" }],
    readableProjects: [{ id: OWNER, name: "AcmeStats" }],
    loading: false,
    error: null,
  };
}

function entry(
  patch: Partial<RelationshipMappingDraft> = {},
): RelationshipMappingDraft {
  return {
    relationship_type: "",
    source_columns: ["teamid"],
    target_identity_columns: [],
    ...patch,
  };
}

async function render(node: React.ReactNode) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(node));
  return {
    host,
    async unmount() {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

async function choose(select: HTMLSelectElement, value: string) {
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

afterEach(() => vi.mocked(apiFetch).mockReset());

describe("identifier target options", () => {
  it("offers the project and kind the link kind declares, or every declared one", () => {
    expect(identifierProjectOptions("works_for", context())).toEqual([OWNER]);
    expect(identifierProjectOptions("played_for", context())).toEqual([null]);
    expect(identifierProjectOptions("", context())).toEqual([null, OWNER]);
    expect(identifierKindOptions("works_for", OWNER, context(), local)).toEqual([
      "team",
    ]);
    expect(identifierKindOptions("", null, context(), local)).toEqual([
      "team",
      "venue",
    ]);
    expect(identifierKindOptions("", OWNER, context(), local)).toEqual(["team"]);
  });

  it("leaves the kind open when the link kind accepts any kind", () => {
    const anyKind: RelationshipTargetContext = {
      ...context(),
      linkTypes: [...linkTypes, linkType("mentions", "*", null)],
    };
    expect(identifierKindOptions("mentions", null, anyKind, local)).toEqual([
      "team",
      "venue",
    ]);
    expect(identifierKindOptions("", null, anyKind, [])).toEqual(["team"]);
    expect(
      identifierTargetPatch(entry({ relationship_type: "mentions" }), anyKind.linkTypes),
    ).toMatchObject({ target_entity_type: null, target_project_id: null });
  });

  it("fills the link kind only when exactly one targets the kind", () => {
    expect(soleLinkTypeForKind(OWNER, "team", linkTypes)).toBe("works_for");
    expect(soleLinkTypeForKind(null, "venue", linkTypes)).toBeNull();
    const anyKind = [...linkTypes, linkType("mentions", "*", null)];
    expect(soleLinkTypeForKind(null, "venue", anyKind)).toBe("mentions");
    expect(soleLinkTypeForKind(null, "team", anyKind)).toBeNull();
  });

  it("switches a row to identifier matching and clears its mapping target", () => {
    expect(
      identifierTargetPatch(
        entry({
          relationship_type: "works_for",
          source_columns: ["a", "b"],
          target_mapping_id: "m1",
          target_identity_columns: ["key"],
        }),
        linkTypes,
      ),
    ).toEqual({
      target_identifier_namespace: "",
      source_record_entity_type: null,
      source_record_project_id: null,
      target_mapping_id: null,
      target_datatable_id: null,
      target_identity_columns: [],
      target_project_id: OWNER,
      target_entity_type: "team",
      source_columns: ["a"],
    });
  });

  it("asks the target project for the namespaces declared unique for the kind", async () => {
    vi.mocked(apiFetch).mockResolvedValue([]);
    await listIdentifierTargetNamespaces(OWNER, "team");
    expect(apiFetch).toHaveBeenCalledWith(
      `/projects/${OWNER}/ontology/tabular/identifier-target-namespaces?entity_type=team`,
      { signal: undefined },
    );
  });
});

describe("identifier relationship config", () => {
  it("sends exactly the documented entry and drops keys a save refuses", () => {
    const row = entry({
      relationship_type: "works_for",
      target_entity_type: "team",
      target_identifier_namespace: "court_metrics_team_id",
      target_project_id: OWNER,
      target_identity_columns: ["stale"],
      target_mapping_id: "stale",
      preserved: { confidence: 0.9, join_table_id: "j", unresolved_target_policy: "create" },
    });
    expect(relationshipMappingsToConfig([row])).toEqual([
      {
        confidence: 0.9,
        relationship_type: "works_for",
        source_columns: ["teamid"],
        source_value_format: undefined,
        target_entity_type: "team",
        target_identifier_namespace: "court_metrics_team_id",
        target_project_id: OWNER,
        valid_time_mode: undefined,
        valid_from_column: undefined,
        valid_to_column: undefined,
        valid_from_date: undefined,
        valid_to_date: undefined,
      },
    ]);
  });

  it("round-trips a saved entry and leaves an unfinished row out", () => {
    const [parsed] = relationshipMappingsFromConfig([
      {
        relationship_type: "played_for",
        source_columns: ["teamid"],
        target_entity_type: "team",
        target_identifier_namespace: "court_metrics_team_id",
      },
    ]);
    expect(isIdentifierTarget(parsed)).toBe(true);
    expect(parsed.preserved).toEqual({});
    expect(relationshipMappingsToConfig([parsed])[0]).toMatchObject({
      target_identifier_namespace: "court_metrics_team_id",
    });
    expect(
      relationshipMappingsToConfig([
        { ...parsed, target_identifier_namespace: "" },
      ]),
    ).toEqual([]);
    expect(isIdentifierTarget(entry())).toBe(false);
  });
});

describe("matching by identifier in the target picker", () => {
  it("offers Match by identifier and switches the row to it", async () => {
    const onChange = vi.fn();
    const view = await render(
      <RelationshipTargetSelect
        entry={entry({ relationship_type: "works_for" })}
        context={context()}
        localCandidates={local}
        disabled={false}
        onChange={onChange}
      />,
    );
    try {
      await choose(view.host.querySelector("select")!, IDENTIFIER_TARGET_VALUE);
      expect(onChange).toHaveBeenCalledWith(
        expect.objectContaining({
          target_identifier_namespace: "",
          target_project_id: OWNER,
          target_entity_type: "team",
        }),
      );
    } finally {
      await view.unmount();
    }
  });

  it("lists only the namespaces the target project accepts and explains the rule", async () => {
    vi.mocked(apiFetch).mockResolvedValue([
      { name: "court_metrics_team_id", display_name: "Court Metrics team ID" },
    ]);
    const onChange = vi.fn();
    const view = await render(
      <IdentifierTargetFields
        entry={entry({
          relationship_type: "works_for",
          target_project_id: OWNER,
          target_entity_type: "team",
          target_identifier_namespace: "",
        })}
        context={context()}
        localCandidates={local}
        disabled={false}
        onChange={onChange}
      />,
    );
    try {
      expect(apiFetch).toHaveBeenCalledWith(
        `/projects/${OWNER}/ontology/tabular/identifier-target-namespaces?entity_type=team`,
        expect.anything(),
      );
      const namespace = view.host.querySelector<HTMLSelectElement>(
        'select[aria-label="Identifier type"]',
      )!;
      expect([...namespace.options].map((option) => option.value)).toEqual([
        "",
        "court_metrics_team_id",
      ]);
      expect(
        view.host.querySelector<HTMLSelectElement>(
          'select[aria-label="Kind of record"]',
        )!.disabled,
      ).toBe(true);
      expect(view.host.textContent).toContain(
        "Rows link only when exactly one record holds the value. No records are created.",
      );
      await choose(namespace, "court_metrics_team_id");
      expect(onChange).toHaveBeenCalledWith({
        target_identifier_namespace: "court_metrics_team_id",
      });
    } finally {
      await view.unmount();
    }
  });

  it("says how to declare a namespace when none is unique for the kind", async () => {
    vi.mocked(apiFetch).mockResolvedValue([]);
    const view = await render(
      <IdentifierTargetFields
        entry={entry({
          relationship_type: "played_for",
          target_entity_type: "team",
          target_identifier_namespace: "",
        })}
        context={context()}
        localCandidates={local}
        disabled={false}
        onChange={vi.fn()}
      />,
    );
    try {
      expect(apiFetch).toHaveBeenCalledWith(
        "/projects/this-project/ontology/tabular/identifier-target-namespaces?entity_type=team",
        expect.anything(),
      );
      expect(view.host.textContent).toContain(
        "No identifier type is declared unique for team in This project.",
      );
    } finally {
      await view.unmount();
    }
  });
});
