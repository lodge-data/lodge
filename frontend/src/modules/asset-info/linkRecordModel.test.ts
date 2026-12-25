import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/api/client";
import type { RelationshipTypeDetail } from "@/modules/ontology-studio/schemaApi";
import {
  isManualLink,
  kindAndAncestors,
  kindAndDescendants,
  linkErrorMessage,
  linkKindChoices,
  linkRecordBody,
} from "./linkRecordModel";

const HOME = "11111111-1111-4111-8111-111111111111";
const TEAM_DATA = "22222222-2222-4222-8222-222222222222";

function linkType(overrides: Partial<RelationshipTypeDetail>): RelationshipTypeDetail {
  return {
    id: overrides.name ?? "link",
    name: "link",
    display_name: "",
    description: null,
    from_entity_type: "*",
    to_entity_type: "*",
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
    ...overrides,
  };
}

const KINDS = [
  { name: "note", parent_type: null },
  { name: "game_note", parent_type: "note" },
  { name: "game", parent_type: null },
  { name: "bowl_game", parent_type: "game" },
];

describe("kind hierarchy", () => {
  it("walks up to broader kinds and down to narrower ones", () => {
    expect([...kindAndAncestors("game_note", KINDS)].sort()).toEqual(["game_note", "note"]);
    expect(kindAndDescendants("game", KINDS)).toEqual(["bowl_game", "game"]);
  });

  it("stops on a parent cycle", () => {
    const cyclic = [
      { name: "a", parent_type: "b" },
      { name: "b", parent_type: "a" },
    ];
    expect([...kindAndAncestors("a", cyclic)].sort()).toEqual(["a", "b"]);
    expect(kindAndDescendants("a", cyclic)).toEqual(["a", "b"]);
  });
});

describe("linkKindChoices", () => {
  it("offers a link kind whose other side is in another project", () => {
    const covers = linkType({
      name: "note_covers_game",
      from_entity_type: "game_note",
      to_entity_type: "game",
      to_type_project_id: TEAM_DATA,
    });
    const choices = linkKindChoices([covers], "game_note", KINDS, HOME);
    expect(choices).toHaveLength(1);
    expect(choices[0]).toMatchObject({
      key: "note_covers_game:from",
      role: "from",
      otherProjectId: TEAM_DATA,
      otherEntityType: "game",
    });
  });

  it("accepts a record whose kind is narrower than the declared side", () => {
    const about = linkType({ name: "about", from_entity_type: "note", to_entity_type: "game" });
    expect(linkKindChoices([about], "game_note", KINDS, HOME).map((c) => c.key)).toEqual([
      "about:from",
    ]);
    expect(linkKindChoices([about], "game", KINDS, HOME).map((c) => c.key)).toEqual([
      "about:to",
    ]);
  });

  it("never puts this record on a side that names another project", () => {
    const foreign = linkType({
      name: "foreign_from",
      from_entity_type: "game_note",
      from_type_project_id: TEAM_DATA,
      to_entity_type: "game",
    });
    expect(linkKindChoices([foreign], "game_note", KINDS, HOME)).toEqual([]);
  });

  it("offers both directions when both sides fit, and skips retired kinds", () => {
    const related = linkType({ name: "related_to" });
    const retired = linkType({ name: "old", deprecated_at: "2026-10-01T00:00:00Z" });
    const keys = linkKindChoices([related, retired], "game", KINDS, HOME).map((c) => c.key);
    expect(keys).toEqual(["related_to:from", "related_to:to"]);
  });

  it("skips link kinds whose sides do not fit the record", () => {
    const plays = linkType({ name: "plays_for", from_entity_type: "player", to_entity_type: "team" });
    expect(linkKindChoices([plays], "game_note", KINDS, HOME)).toEqual([]);
  });
});

describe("linkRecordBody", () => {
  it("puts this record on the side its choice takes", () => {
    const covers = linkType({ name: "note_covers_game", to_type_project_id: TEAM_DATA });
    const [asFrom, asTo] = linkKindChoices([covers], "game_note", KINDS, HOME);
    expect(linkRecordBody(HOME, asFrom, "note-1", "game-1")).toEqual({
      project_id: HOME,
      relationship_type: "note_covers_game",
      from_entity_id: "note-1",
      to_entity_id: "game-1",
    });
    expect(asTo).toBeUndefined();
    const related = linkType({ name: "related_to" });
    const toChoice = linkKindChoices([related], "game", KINDS, HOME)[1];
    expect(linkRecordBody(HOME, toChoice, "game-1", "game-2")).toEqual({
      project_id: HOME,
      relationship_type: "related_to",
      from_entity_id: "game-2",
      to_entity_id: "game-1",
    });
  });
});

describe("isManualLink", () => {
  it("recognizes links a person added by hand", () => {
    expect(isManualLink({ review_status: "manual_asserted" })).toBe(true);
    expect(isManualLink({ lineage: { projector_id: "manual_graph_fact_assertion" } })).toBe(true);
    expect(isManualLink({ review_status: "accepted", lineage: { projector_id: "tabular" } })).toBe(
      false,
    );
    expect(isManualLink({})).toBe(false);
  });
});

describe("linkErrorMessage", () => {
  const error = (status: number, detail?: string) =>
    new ApiRequestError({ status, message: "Request failed", detail });

  it("explains each refusal in plain words", () => {
    expect(linkErrorMessage(error(403))).toBe(
      "You do not have permission to change links in this project.",
    );
    expect(linkErrorMessage(error(404))).toBe(
      "That record or link no longer exists, or you cannot read it.",
    );
    expect(linkErrorMessage(error(409, "Branch is merged"))).toBe(
      "The link could not be changed: Branch is merged",
    );
    expect(linkErrorMessage(error(422, "Kind does not match"))).toBe(
      "The link was refused: Kind does not match",
    );
    expect(linkErrorMessage(error(500, "Server broke"))).toBe("Server broke");
    expect(linkErrorMessage(new Error("Network down"))).toBe("Network down");
  });
});
