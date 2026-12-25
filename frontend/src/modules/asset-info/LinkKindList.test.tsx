import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import type { RelationshipTypeDetail } from "@/modules/ontology-studio/schemaApi";
import { LinkKindList } from "./LinkKindList";
import { linkKindChoices } from "./linkRecordModel";

const HOME = "11111111-1111-4111-8111-111111111111";

function linkType(name: string, from: string, to: string): RelationshipTypeDetail {
  return {
    id: name,
    name,
    display_name: name,
    description: null,
    from_entity_type: from,
    to_entity_type: to,
    from_type_project_id: null,
    to_type_project_id: null,
    cardinality: "many_to_many",
    properties: [],
    predicate_aliases: null,
    inference_enabled: false,
    inference_policy: null,
    deprecated_at: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
  };
}

it("describes each direction as a full sentence", () => {
  const choices = linkKindChoices(
    [linkType("teammate_of", "player", "player"), linkType("related_to", "*", "*")],
    "player",
    [{ name: "player", parent_type: null }],
    HOME,
  );
  const html = renderToStaticMarkup(
    <LinkKindList
      recordType="player"
      options={{
        choices,
        canReadOther: () => true,
        projectName: () => "this project",
        loading: false,
        error: null,
      }}
      selected={null}
      onSelect={() => {}}
    />,
  );
  expect(html).toContain("This record links to a player in this project.");
  expect(html).toContain("A player in this project links to this record.");
  expect(html).toContain("This record links to any record in this project.");
  expect(html).toContain("Any record in this project links to this record.");
});
