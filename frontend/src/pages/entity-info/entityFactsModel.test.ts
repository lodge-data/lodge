import { describe, expect, it } from "vitest";

import type { EntityProfileClaimGroup } from "@/modules/network-analysis/types";

import {
  buildEntityFacts,
  factEvidenceCount,
  factValueCount,
  filterEntityFacts,
  readableLabel,
} from "./entityFactsModel";
import { typeSchemaFor } from "./propertySchema";

function claim(
  property_name: string,
  current_value: unknown,
  overrides: Partial<EntityProfileClaimGroup> = {},
): EntityProfileClaimGroup {
  return {
    property_name,
    current_value,
    evidence_count: 1,
    source_kinds: ["datatable"],
    source_counts: { datatable: 1 },
    value_fingerprints: ["a"],
    has_conflict: false,
    statuses: ["active"],
    latest_recorded_at: null,
    confidence: null,
    ...overrides,
  };
}

const schema = typeSchemaFor(
  [
    {
      name: "athlete",
      properties: [
        { name: "player_id", type: "string", required: true },
        { name: "height", type: "number" },
        { name: "team", type: "string", temporal: true },
        { name: "hometown", type: "string" },
        { name: "nickname", type: "string" },
      ],
    },
  ],
  "athlete",
);

const hidden = (name: string) => name.startsWith("_");

describe("buildEntityFacts", () => {
  it("sections facts by what the schema declares, in schema order", () => {
    const model = buildEntityFacts({
      properties: { height: 74, player_id: "p1", team: "Iowa", zeta: "z", alpha: "a" },
      claims: [],
      provenance: null,
      schema,
      sources: null,
      isHidden: hidden,
    });
    expect(model.sections.map((section) => section.id)).toEqual([
      "identity",
      "details",
      "over_time",
      "undeclared",
    ]);
    expect(model.sections[0].facts.map((fact) => fact.name)).toEqual(["player_id"]);
    expect(model.sections[1].facts.map((fact) => fact.name)).toEqual(["height"]);
    expect(model.sections[2].facts.map((fact) => fact.name)).toEqual(["team"]);
    expect(model.sections[3].facts.map((fact) => fact.name)).toEqual(["alpha", "zeta"]);
  });

  it("collapses declared properties without a value into the empty list", () => {
    const model = buildEntityFacts({
      properties: { player_id: "p1", nickname: "" },
      claims: [],
      provenance: null,
      schema,
      sources: null,
      isHidden: hidden,
    });
    expect(model.empty.map((fact) => fact.name)).toEqual(["height", "hometown", "nickname"]);
    expect(model.filledCount).toBe(2);
  });

  it("keeps a time-varying fact with no flat value, since its history may hold one", () => {
    const model = buildEntityFacts({
      properties: {},
      claims: [],
      provenance: null,
      schema,
      sources: null,
      isHidden: hidden,
    });
    expect(model.sections.flatMap((section) => section.facts).map((fact) => fact.name)).toEqual([
      "team",
    ]);
  });

  it("merges claims with profile values and leaves out header and hidden names", () => {
    const model = buildEntityFacts({
      properties: { height: 74, _row: "r1" },
      claims: [
        claim("height", 73),
        claim("canonical_name", "Theo"),
        claim("context_summary", "A guard"),
        claim("position", "G"),
      ],
      provenance: null,
      schema: null,
      sources: null,
      isHidden: hidden,
    });
    const facts = model.sections.flatMap((section) => section.facts);
    expect(facts.map((fact) => [fact.name, fact.value])).toEqual([
      ["height", 74],
      ["position", "G"],
    ]);
    expect(facts[0].claim?.current_value).toBe(73);
  });
});

describe("id-like property names", () => {
  const idLike = (name: string) => name.endsWith("_id");
  const teamId = "aaaaaaaa-0000-4000-8000-000000000001";

  it("shows an id-like name a source asserted, and hides one nobody did", () => {
    const model = buildEntityFacts({
      properties: { team_entity_id: teamId, opponent_entity_id: teamId, row_source_id: "x" },
      claims: [claim("team_entity_id", teamId), claim("opponent_entity_id", teamId)],
      provenance: null,
      schema: null,
      sources: null,
      isHidden: idLike,
    });
    expect(model.sections.flatMap((section) => section.facts).map((fact) => fact.name)).toEqual([
      "opponent_entity_id",
      "team_entity_id",
    ]);
  });

  it("shows an id-like name the type declares, even with no claim", () => {
    const model = buildEntityFacts({
      properties: { player_id: "p1" },
      claims: [],
      provenance: null,
      schema,
      sources: null,
      isHidden: idLike,
    });
    expect(model.sections[0].facts.map((fact) => fact.name)).toEqual(["player_id"]);
  });
});

describe("fact counts", () => {
  it("counts list items and disagreeing sources as values", () => {
    const [list] = buildEntityFacts({
      properties: { positions: ["G", "F", "C"] },
      claims: [],
      provenance: null,
      schema: null,
      sources: null,
      isHidden: hidden,
    }).sections[0].facts;
    expect(factValueCount(list)).toBe(3);

    const [conflict] = buildEntityFacts({
      properties: { height: 74 },
      claims: [
        claim("height", 74, {
          has_conflict: true,
          value_fingerprints: ["a", "b"],
          value_fingerprint_count: 4,
          evidence_count: 5,
        }),
      ],
      provenance: null,
      schema: null,
      sources: null,
      isHidden: hidden,
    }).sections[0].facts;
    expect(factValueCount(conflict)).toBe(4);
    expect(factEvidenceCount(conflict)).toBe(5);
  });
});

describe("filterEntityFacts", () => {
  it("matches label, value and source name, case-insensitively", () => {
    const model = buildEntityFacts({
      properties: { height: 74, hometown: "Ames", player_id: "p1" },
      claims: [],
      provenance: null,
      schema,
      sources: { player_id: [{ kind: "datatable", id: "t1", name: "Roster tab" }] },
      isHidden: hidden,
    });
    const names = (query: string) =>
      filterEntityFacts(model, query).sections.flatMap((section) =>
        section.facts.map((fact) => fact.name),
      );
    expect(names("HEIGHT")).toEqual(["height"]);
    expect(names("ames")).toEqual(["hometown"]);
    expect(names("roster")).toEqual(["player_id"]);
    expect(filterEntityFacts(model, "nick").empty.map((fact) => fact.name)).toEqual([
      "nickname",
    ]);
    expect(filterEntityFacts(model, "nothing here").filledCount).toBe(0);
  });
});

describe("readableLabel", () => {
  it("splits snake and camel case into words, capitalizing only the first", () => {
    expect(readableLabel("jersey_number")).toBe("Jersey number");
    expect(readableLabel("birthDate")).toBe("Birth Date");
  });
});
