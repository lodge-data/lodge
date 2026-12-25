import { describe, expect, it } from "vitest";

import type { AppTemplate } from "./api";
import {
  buildInstallRequest,
  chooseEntity,
  chooseRelationship,
  compatibleEntityTargets,
  compatibleRelationshipTargets,
  initialChoices,
  unansweredSockets,
  type TargetOntology,
} from "./bindingForm";

const template: AppTemplate = {
  id: "t1",
  project_id: "tp",
  name: "Pipeline CRM",
  description: null,
  visibility: "organization",
  category: null,
  organization_name: "Acme",
  published_at: "2026-11-01T00:00:00Z",
  version: 1,
  entity_types: [
    {
      name: "deal",
      display_name: "Deal",
      description: null,
      stratum: "operational",
      states: ["open", "won", "lost"],
      properties: ["amount"],
      suggestion: "builder_candidate",
    },
    {
      name: "touch",
      display_name: "Touch",
      description: null,
      stratum: "operational",
      states: ["logged"],
      properties: [],
      suggestion: null,
    },
    {
      name: "person",
      display_name: "Person",
      description: null,
      stratum: "world",
      states: [],
      properties: ["name", "email"],
      // Suggests an operational type: never a valid bind for a world socket.
      suggestion: "builder_touch",
    },
  ],
  contents: {
    operation_types: ["Log touch"],
    rules: [],
    pipelines: [],
    agent_tasks: [],
    functions: [],
    connectors: [],
  },
  screenshots: [],
  relationship_types: [
    {
      name: "deal_touch",
      display_name: "Deal touch",
      description: null,
      from_entity_type: "deal",
      to_entity_type: "touch",
      suggestion: "builder_touch_for",
    },
  ],
};

const live = { deprecated_at: null };
const ontology: TargetOntology = {
  entityTypes: [
    {
      name: "builder_candidate",
      display_name: "Candidate",
      stratum: "operational",
      ...live,
    },
    {
      name: "builder_touch",
      display_name: "Touch",
      stratum: "operational",
      ...live,
    },
    { name: "contact", display_name: "Contact", stratum: "world", ...live },
    {
      name: "old",
      display_name: "Old",
      stratum: "operational",
      deprecated_at: "2026-01-01",
    },
    // Same name as the template's socket: Add must be refused.
    { name: "person", display_name: "Person", stratum: "world", ...live },
  ],
  relationshipTypes: [
    {
      name: "builder_touch_for",
      display_name: "Touch for",
      from_entity_type: "builder_candidate",
      to_entity_type: "builder_touch",
      ...live,
    },
    {
      name: "reverse",
      display_name: "Reverse",
      from_entity_type: "builder_touch",
      to_entity_type: "builder_candidate",
      ...live,
    },
  ],
};

const socket = (name: string) =>
  template.entity_types.find((item) => item.name === name)!;

describe("binding form", () => {
  it("offers only live record types of the same kind", () => {
    expect(
      compatibleEntityTargets(socket("deal"), ontology).map((t) => t.name),
    ).toEqual(["builder_candidate", "builder_touch"]);
    expect(
      compatibleEntityTargets(socket("person"), ontology).map((t) => t.name),
    ).toEqual(["contact", "person"]);
  });

  it("prefills valid suggestions and leaves the rest unanswered", () => {
    const choices = initialChoices(template, ontology);
    expect(choices.entityTypes).toEqual({
      deal: { kind: "bind", target: "builder_candidate" },
      touch: null,
      person: null,
    });
    // An end is unanswered, so the link suggestion cannot apply yet.
    expect(choices.relationshipTypes).toEqual({ deal_touch: null });
  });

  it("prefills a link suggestion whose ends match the prefilled ends", () => {
    const withTouch: AppTemplate = {
      ...template,
      entity_types: template.entity_types.map((item) =>
        item.name === "touch" ? { ...item, suggestion: "builder_touch" } : item,
      ),
    };
    const choices = initialChoices(withTouch, ontology);
    expect(choices.relationshipTypes.deal_touch).toEqual({
      kind: "bind",
      target: "builder_touch_for",
    });
  });

  it("offers only link types whose ends equal the resolved ends", () => {
    let choices = initialChoices(template, ontology);
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "bind", target: "builder_touch" },
      ontology,
    );
    expect(
      compatibleRelationshipTargets(
        template.relationship_types[0],
        choices,
        ontology,
      ).map((t) => t.name),
    ).toEqual(["builder_touch_for"]);
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "add" },
      ontology,
    );
    expect(
      compatibleRelationshipTargets(
        template.relationship_types[0],
        choices,
        ontology,
      ),
    ).toEqual([]);
  });

  it("treats an any-record-type end as answered and accepts wildcard link ends", () => {
    const wildcard: AppTemplate = {
      ...template,
      relationship_types: [
        {
          name: "deal_note",
          display_name: "Deal note",
          description: null,
          from_entity_type: "deal",
          to_entity_type: "*",
          suggestion: null,
        },
      ],
    };
    const withWildcardTarget: TargetOntology = {
      ...ontology,
      relationshipTypes: [
        ...ontology.relationshipTypes,
        {
          name: "noted_on",
          display_name: "Noted on",
          from_entity_type: "*",
          to_entity_type: "*",
          ...live,
        },
      ],
    };
    const choices = initialChoices(wildcard, withWildcardTarget);
    // deal is prefilled, and "*" is not a record type to answer.
    expect(
      compatibleRelationshipTargets(
        wildcard.relationship_types[0],
        choices,
        withWildcardTarget,
      ).map((t) => t.name),
    ).toEqual(["noted_on"]);
  });

  it("accepts a project link whose end is any record type", () => {
    let choices = initialChoices(template, {
      ...ontology,
      relationshipTypes: [
        {
          name: "about_anything",
          display_name: "About",
          from_entity_type: "builder_candidate",
          to_entity_type: "*",
          ...live,
        },
      ],
    });
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "add" },
      ontology,
    );
    expect(
      compatibleRelationshipTargets(template.relationship_types[0], choices, {
        ...ontology,
        relationshipTypes: [
          {
            name: "about_anything",
            display_name: "About",
            from_entity_type: "builder_candidate",
            to_entity_type: "*",
            ...live,
          },
        ],
      }).map((t) => t.name),
    ).toEqual(["about_anything"]);
  });

  it("enables install only once every socket has a valid answer", () => {
    let choices = initialChoices(template, ontology);
    expect(unansweredSockets(template, choices, ontology)).toEqual([
      "touch",
      "person",
      "deal_touch",
    ]);
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "add" },
      ontology,
    );
    // Add is refused: the project already has a "person" record type.
    choices = chooseEntity(
      template,
      choices,
      "person",
      { kind: "add" },
      ontology,
    );
    expect(unansweredSockets(template, choices, ontology)).toEqual([
      "person",
      "deal_touch",
    ]);
    choices = chooseEntity(
      template,
      choices,
      "person",
      { kind: "skip" },
      ontology,
    );
    choices = chooseRelationship(choices, "deal_touch", { kind: "add" });
    expect(unansweredSockets(template, choices, ontology)).toEqual([]);
    expect(buildInstallRequest(template, choices)).toEqual({
      entity_types: {
        deal: { bind: "builder_candidate" },
        touch: { add: true },
        person: { skip: true },
      },
      relationship_types: { deal_touch: { add: true } },
    });
  });

  it("leaves a link empty when one of its ends is left empty", () => {
    let choices = initialChoices(template, ontology);
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "add" },
      ontology,
    );
    choices = chooseRelationship(choices, "deal_touch", { kind: "add" });
    choices = chooseEntity(
      template,
      choices,
      "deal",
      { kind: "skip" },
      ontology,
    );
    expect(choices.relationshipTypes.deal_touch).toEqual({ kind: "skip" });
  });

  it("clears a link answer the new ends no longer allow", () => {
    let choices = initialChoices(template, ontology);
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "bind", target: "builder_touch" },
      ontology,
    );
    choices = chooseRelationship(choices, "deal_touch", {
      kind: "bind",
      target: "builder_touch_for",
    });
    choices = chooseEntity(
      template,
      choices,
      "touch",
      { kind: "add" },
      ontology,
    );
    expect(choices.relationshipTypes.deal_touch).toBeNull();
  });

  it("refuses a bind to a type outside the compatible list", () => {
    let choices = initialChoices(template, ontology);
    choices = chooseEntity(
      template,
      choices,
      "person",
      { kind: "bind", target: "builder_candidate" },
      ontology,
    );
    expect(unansweredSockets(template, choices, ontology)).toContain("person");
  });

  it("never builds a request with an unanswered socket", () => {
    expect(() =>
      buildInstallRequest(template, initialChoices(template, ontology)),
    ).toThrow();
  });
});
