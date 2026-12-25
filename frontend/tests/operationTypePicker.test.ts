import { describe, expect, it } from "vitest";

import type { OntologyVocabulary } from "@/modules/pipelines/inspectors/OntologyConfigPickers";
import { operationTypeGroupsForPicker } from "@/modules/pipelines/inspectors/operationTypePickerModel";

describe("operationTypeGroupsForPicker", () => {
  it("hides active legacy actions attached to world entity types", () => {
    const vocabulary: OntologyVocabulary = {
      relationshipTypes: [],
      propertyDefinitions: [],
      entityTypes: [
        {
          name: "parish",
          display_name: "Parish",
          stratum: "world",
          operational: false,
          states: [{ name: "qualified", display_name: "Qualified" }],
          properties: [],
          operations: [
            {
              id: "legacy-parish-action",
              name: "qualify_parish",
              display_name: "Qualify parish",
              target_entity_type: "parish",
              status: "active",
              allowed_source_states: ["new"],
              resulting_state: "qualified",
              execution_adapter: "noop",
            },
          ],
        },
        {
          name: "email_campaign",
          display_name: "Email Campaign",
          stratum: "operational",
          operational: true,
          states: [{ name: "new", display_name: "New" }],
          properties: [],
          operations: [
            {
              id: "campaign-action",
              name: "draft_campaign_email",
              display_name: "Draft campaign email",
              target_entity_type: "email_campaign",
              status: "active",
              allowed_source_states: ["new"],
              resulting_state: "drafted",
              execution_adapter: "noop",
            },
          ],
        },
      ],
    };

    const groups = operationTypeGroupsForPicker(vocabulary);

    expect(groups.map((group) => group.name)).toEqual(["email_campaign"]);
    expect(groups[0].operations.map((operation) => operation.name)).toEqual([
      "draft_campaign_email",
    ]);
  });
});
