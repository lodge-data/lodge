import { describe, expect, it } from "vitest";

import type {
  AppTemplateUpdatePreview,
  DefinitionChangeItem,
  FileChangeItem,
} from "./api";
import {
  answerSide,
  buildApply,
  definitionDifferences,
  establishedEnds,
  hasConflictMarkers,
  initialUpdateChoices,
  NO_ANSWERS,
  openConflicts,
  sideAnswer,
  updateRequest,
} from "./updateForm";

const conflictFile: FileChangeItem = {
  path: "src/main.tsx",
  status: "conflict",
  conflict: "both_changed",
  base: "a\n",
  ours: "mine\n",
  theirs: "theirs\n",
  result: "<<<<<<< yours\nmine\n=======\ntheirs\n>>>>>>> template v2\n",
};

const actionConflict: DefinitionChangeItem = {
  kind: "operation type",
  source_id: "op-1",
  name: "log_touch",
  action: "conflict",
  summary: "You and the template both changed action log_touch.",
  missing: [],
  yours: {
    name: "log_touch",
    display_name: "Log a builder touch",
    parameter_schema: { properties: { text: {} } },
    allowed_source_states: ["open"],
  },
  template: {
    name: "log_touch",
    display_name: "Record touch",
    parameter_schema: { properties: { text: {}, channel: {} } },
    allowed_source_states: ["open"],
  },
  installed_id: "op-9",
};

function preview(
  overrides: Partial<AppTemplateUpdatePreview> = {},
): AppTemplateUpdatePreview {
  return {
    install_id: "i1",
    template_id: "t1",
    template_name: "Pipeline CRM",
    app_workspace_id: "app-1",
    app_name: "Deal board",
    from_version: 1,
    to_version: 2,
    app_revision: 3,
    new_sockets: { entity_types: [], relationship_types: [] },
    unanswered: [],
    type_changes: [],
    definitions: [],
    files: [],
    dependencies: [],
    source_directories: [],
    conflicts: 0,
    digest: "d".repeat(64),
    ...overrides,
  };
}

describe("new sockets", () => {
  const withLink = preview({
    new_sockets: {
      entity_types: [
        {
          name: "company",
          display_name: "Company",
          description: null,
          stratum: "world",
          states: [],
          properties: ["domain"],
          suggestion: "account",
        },
      ],
      relationship_types: [
        {
          name: "deal_company",
          display_name: "Deal company",
          description: null,
          from_entity_type: "deal",
          to_entity_type: "company",
          resolved_from: "builder_candidate",
          resolved_to: "account",
          suggestion: null,
        },
        {
          name: "person_deal",
          display_name: "Person deal",
          description: null,
          from_entity_type: "person",
          to_entity_type: "deal",
          resolved_from: null,
          resolved_to: "builder_candidate",
          suggestion: null,
        },
      ],
    },
  });

  it("fixes ends an earlier version bound, and leaves new ends to answer", () => {
    expect(establishedEnds(withLink)).toEqual({
      deal: { kind: "bind", target: "builder_candidate" },
      person: { kind: "skip" },
    });
  });

  it("reads established ends as the installer's types when matching links", () => {
    const choices = initialUpdateChoices(withLink, {
      entityTypes: [
        {
          name: "account",
          display_name: "Account",
          stratum: "world",
          deprecated_at: null,
        },
      ],
      relationshipTypes: [],
    });
    expect(choices.entityTypes.company).toEqual({
      kind: "bind",
      target: "account",
    });
    // A link whose established end was left empty is left empty too.
    expect(choices.relationshipTypes.person_deal).toEqual({ kind: "skip" });
    expect(choices.relationshipTypes.deal_company).toBeNull();
  });

  it("sends answers only for the new sockets", () => {
    const request = updateRequest(withLink, {
      entityTypes: {
        deal: { kind: "bind", target: "builder_candidate" },
        person: { kind: "skip" },
        company: { kind: "add" },
      },
      relationshipTypes: {
        deal_company: { kind: "add" },
        person_deal: { kind: "skip" },
      },
    });
    expect(request).toEqual({
      to_version: 2,
      entity_types: { company: { add: true } },
      relationship_types: {
        deal_company: { add: true },
        person_deal: { skip: true },
      },
    });
  });
});

describe("conflicts", () => {
  const conflicted = preview({
    files: [conflictFile],
    dependencies: [
      {
        name: "react",
        status: "conflict",
        base: "18.0.0",
        ours: "18.2.0",
        theirs: "18.3.1",
        result: null,
      },
    ],
    definitions: [actionConflict],
    conflicts: 3,
  });

  it("finds marker lines only at the start of a line", () => {
    expect(hasConflictMarkers(conflictFile.result!)).toBe(true);
    expect(hasConflictMarkers("const a = '<<<<<<< yours';\n")).toBe(false);
    expect(hasConflictMarkers("merged\n")).toBe(false);
  });

  it("keeps every conflict open until each has an answer without markers", () => {
    expect(openConflicts(conflicted, NO_ANSWERS)).toEqual([
      "src/main.tsx",
      "react",
      "log_touch",
    ]);
    const answers = {
      files: { "src/main.tsx": { content: conflictFile.result! } },
      dependencies: { react: "template" as const },
      definitions: { "op-1": "yours" as const },
    };
    expect(openConflicts(conflicted, answers)).toEqual(["src/main.tsx"]);
    expect(() =>
      buildApply(conflicted, updateRequest(conflicted, null), answers),
    ).toThrow(/src\/main.tsx/);
    const resolved = {
      ...answers,
      files: { "src/main.tsx": { content: "both\n" } },
    };
    expect(
      buildApply(conflicted, updateRequest(conflicted, null), resolved),
    ).toEqual({
      to_version: 2,
      entity_types: {},
      relationship_types: {},
      digest: "d".repeat(64),
      files: { "src/main.tsx": { content: "both\n" } },
      dependencies: { react: "template" },
      definitions: { "op-1": "yours" },
    });
  });

  it("takes a side whole, deleting the file when that side has none", () => {
    expect(sideAnswer(conflictFile, "yours")).toEqual({ content: "mine\n" });
    const deletedByTemplate = { ...conflictFile, theirs: null };
    expect(sideAnswer(deletedByTemplate, "template")).toEqual({ delete: true });
    expect(answerSide(conflictFile, { content: "theirs\n" })).toBe("template");
    expect(answerSide(conflictFile, { content: "both\n" })).toBe("edited");
    expect(answerSide(conflictFile, undefined)).toBeNull();
  });

  it("reads an action conflict field by field in words", () => {
    expect(definitionDifferences(actionConflict)).toEqual([
      expect.objectContaining({
        field: "display_name",
        yours: "Log a builder touch",
        template: "Record touch",
        detailOnly: false,
      }),
      expect.objectContaining({
        field: "parameter_schema",
        yours: "text",
        template: "channel, text",
        detailOnly: false,
      }),
    ]);
  });
});
