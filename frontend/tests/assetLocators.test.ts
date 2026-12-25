import { describe, expect, it } from "vitest";

import { formatLocatorBreadcrumb } from "../src/modules/workspace/assetLocators";

describe("formatLocatorBreadcrumb", () => {
  it("renders document paragraph and span breadcrumbs", () => {
    expect(
      formatLocatorBreadcrumb("document", {
        paragraph_id: 8,
        start_offset: 120,
        end_offset: 180,
      }),
    ).toBe("Document > paragraph 8 > chars 120-180");
  });

  it("renders DataTable cell breadcrumbs", () => {
    expect(
      formatLocatorBreadcrumb("datatable", {
        cell: { row_id: 42, column: "risk_score" },
      }),
    ).toBe("Table > row 42 > risk_score");
  });

  it("keeps DataTable row breadcrumbs readable when row fingerprints are present", () => {
    expect(
      formatLocatorBreadcrumb("datatable", {
        row_ids: [18],
        row_key:
          "17b3a17ca71969221f143ef27ef8daf637477ff2b35e2ac317c809f508fd8f73",
        columns: Array.from({ length: 56 }, (_, index) => `column_${index}`),
      }),
    ).toBe("Table > row 18 > 56 columns");

    expect(
      formatLocatorBreadcrumb("datatable", {
        row_key:
          "17b3a17ca71969221f143ef27ef8daf637477ff2b35e2ac317c809f508fd8f73",
      }),
    ).toBe("Table > selected row");
  });

  it("renders entity property breadcrumbs used by citation pills", () => {
    expect(formatLocatorBreadcrumb("entity", { property: "risk_score" })).toBe(
      "Entity > risk_score",
    );
  });

  it("renders network pin breadcrumbs", () => {
    expect(
      formatLocatorBreadcrumb("network_workspace", {
        pin_id: "00000000-0000-4000-8000-000000000001",
      }),
    ).toBe("Graph > selected pin");
  });

  it("still renders a pre-merge Operations locator, on the kind that absorbed it", () => {
    // The Operations workspace was retired into Ontology Studio. Locators
    // written before that merge are historical records of where a write
    // landed, so the ontology grammar accepts the old spellings rather than
    // rewriting them, and they have to keep rendering as prose.
    expect(
      formatLocatorBreadcrumb("ontology_workspace", {
        surface: "action",
        object_type: "campaign",
        relationship_type: "campaign_owner",
        action_type: "approve_campaign",
        operation_type_id: "00000000-0000-4000-8000-000000000003",
      }),
    ).toBe(
      "Ontology > action > object campaign > relationship campaign_owner > action approve_campaign > selected operation",
    );
  });

  it("renders an ontology vocabulary locator", () => {
    expect(
      formatLocatorBreadcrumb("ontology_workspace", {
        surface: "vocabulary",
        entity_type: "company",
      }),
    ).toBe("Ontology > vocabulary > entity type company");
  });

  it("renders conversation claim breadcrumbs instead of raw locator JSON", () => {
    expect(
      formatLocatorBreadcrumb("chat", {
        message_id: "00000000-0000-4000-8000-000000000123",
        claim_id: "claim-1",
        start_offset: 12,
        end_offset: 115,
      }),
    ).toBe("Chat > selected message > claim claim-1 > chars 12-115");
  });
});
