import { describe, expect, it } from "vitest";

import { initialOntologyStudioDeepLink } from "./ontologyStudioDeepLink";

describe("initialOntologyStudioDeepLink", () => {
  it("retains a run target after workbench routing parameters are consumed", () => {
    const location = {
      pathname: "/projects/project/research",
      search:
        "?map_workspace_id=project&section=extraction&tab=runs&run_id=run-1",
    };
    expect(initialOntologyStudioDeepLink(location, "project")).toEqual({
      section: "extraction",
      payload: { tab: "runs", runId: "run-1" },
    });
    expect(initialOntologyStudioDeepLink(location, "other")).toEqual({
      section: "runtime",
      payload: { tab: "records" },
    });
  });
  it("opens a requested run from the standalone Ontology Studio route", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/workspaces/ontology/workspace/standalone",
        search: "?section=extraction&tab=runs&run_id=run-1",
      }),
    ).toEqual({
      section: "extraction",
      payload: { tab: "runs", runId: "run-1" },
    });
  });

  it("ignores unrelated conversation query parameters", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/research",
        search: "?section=extraction&run_id=run-1",
      }),
    ).toEqual({ section: "runtime", payload: { tab: "records" } });
  });

  it("falls back for an invalid studio section", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search: "?section=unknown",
      }),
    ).toEqual({ section: "runtime", payload: { tab: "records" } });
  });

  it("starts new Studio visits in Explore records", () => {
    for (const pathname of [
      "/projects/project/ontology-studio/workspace",
      "/projects/project/workspaces/ontology/workspace/standalone",
      "/projects/project/research",
    ]) {
      expect(initialOntologyStudioDeepLink({ pathname, search: "" })).toEqual({
        section: "runtime",
        payload: { tab: "records" },
      });
    }
  });

  it("preserves explicit Explore and Operate section links", () => {
    for (const section of ["runtime", "actions", "automations"]) {
      expect(
        initialOntologyStudioDeepLink({
          pathname: "/projects/project/ontology-studio/workspace",
          search: `?section=${section}`,
        }),
      ).toEqual({ section, payload: null });
    }
  });

  it("preserves exact workbench targets from agent receipts", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search:
          "?section=resolution&tab=runs&entity_type=basketball_team&contract_id=contract-11&run_id=run-9",
      }),
    ).toEqual({
      section: "resolution",
      payload: {
        tab: "runs",
        entityType: "basketball_team",
        contractId: "contract-11",
        runId: "run-9",
      },
    });
  });

  it("opens the exact source mapping in the Sources workbench", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search:
          "?section=extraction&tab=sources&mapping_id=mapping-2&source_asset_kind=datatable&source_asset_id=table-3",
      }),
    ).toEqual({
      section: "extraction",
      payload: {
        tab: "sources",
        mappingId: "mapping-2",
        sourceAssetKind: "datatable",
        sourceAssetId: "table-3",
      },
    });
  });

  it("redirects removed Build Sources links into Extraction Sources", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search:
          "?section=setup&source_asset_kind=document&source_asset_id=document-1",
      }),
    ).toEqual({
      section: "extraction",
      payload: {
        tab: "sources",
        sourceAssetKind: "document",
        sourceAssetId: "document-1",
      },
    });
  });

  it("redirects legacy Rules links into Pipelines", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search: "?section=rules&rule_id=rule-4",
      }),
    ).toEqual({
      section: "automations",
      payload: { ruleId: "rule-4" },
    });
  });

  it("redirects legacy Map links to the owning workbench", () => {
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search: "?section=map&entity_type=case",
      }),
    ).toEqual({
      section: "schema",
      payload: { tab: "entity-types", entityType: "case" },
    });
    expect(
      initialOntologyStudioDeepLink({
        pathname: "/projects/project/ontology-studio/workspace",
        search: "?section=map&action_type=escalate_case",
      }),
    ).toEqual({
      section: "actions",
      payload: { actionType: "escalate_case" },
    });
  });
});

it("applies a Data view link only to the explicitly opened Studio", () => {
  const location = {
    pathname: "/projects/project/research",
    search:
      "?workspace_kind=ontology&workspace_id=studio&section=schema&tab=entity-types&entity_type=account",
  };
  expect(initialOntologyStudioDeepLink(location, "studio")).toEqual({
    section: "schema",
    payload: { tab: "entity-types", entityType: "account" },
  });
  expect(initialOntologyStudioDeepLink(location, "another")).toEqual({
    section: "runtime",
    payload: { tab: "records" },
  });
});
