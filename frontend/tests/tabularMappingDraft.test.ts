import { describe, expect, it } from "vitest";

import {
  blankMappingDraft,
  draftFromMappingConfig,
  mappingConfigFromDraft,
  validateMappingDraft,
} from "../src/modules/tabular-ontology/mappingDraft";
import { isLodgeMetadataColumn } from "../src/modules/tabular-ontology/mappingColumns";

describe("tabular ontology mapping drafts", () => {
  it("starts as a manual draft without identity or property heuristics", () => {
    const draft = blankMappingDraft("Healthcare Contacts");

    expect(draft.entity_type).toBe("healthcare_contacts");
    expect(draft.identity_columns).toEqual([]);
    expect(draft.property_mappings).toEqual([]);
    expect(validateMappingDraft(draft, ["name", "email"])).toContain(
      "Choose at least one identity column.",
    );
  });

  it("round-trips an edited mapping config without requiring an AI proposal", () => {
    const draft = draftFromMappingConfig(
      {
        entity_type: "person",
        display_name: "Person",
        identity_columns: ["email"],
        name_template: "{first_name} {last_name}",
        property_mappings: [
          { property: "title", column: "title", type: "string" },
        ],
        aggregation: "latest_per_identity",
        latest_recency_column: "updated_at",
      },
      "Contacts",
    );

    expect(validateMappingDraft(draft, [
      "email",
      "first_name",
      "last_name",
      "title",
      "updated_at",
    ])).toEqual([]);
    expect(mappingConfigFromDraft(draft)).toMatchObject({
      entity_type: "person",
      display_name: "Person",
      identity_columns: ["email"],
      name_template: "{first_name} {last_name}",
      property_mappings: [
        { property: "title", column: "title", type: "string" },
      ],
      aggregation: "latest_per_identity",
      latest_recency_column: "updated_at",
    });
  });

  it("keeps Lodge metadata columns out of ontology properties", () => {
    const draft = draftFromMappingConfig(
      {
        entity_type: "icloud_contact",
        display_name: "iCloud Contact",
        identity_columns: ["email"],
        property_mappings: [
          {
            property: "_lodge_document_title",
            column: "_lodge_document_title",
            type: "string",
          },
          { property: "company", column: "company", type: "string" },
        ],
      },
      "iCloud Contacts",
    );

    expect(isLodgeMetadataColumn("_lodge_document_title")).toBe(true);
    expect(draft.property_mappings).toEqual([
      { property: "company", column: "company", type: "string", preserved: {} },
    ]);
    expect(
      validateMappingDraft(
        {
          ...draft,
          property_mappings: [
            {
              property: "_lodge_document_title",
              column: "_lodge_document_title",
              type: "string",
            },
          ],
        },
        ["email", "company", "_lodge_document_title"],
      ),
    ).toContain(
      "Property row 1 name must start with a lowercase letter and use only lowercase letters, numbers, and underscores.",
    );
  });
});
