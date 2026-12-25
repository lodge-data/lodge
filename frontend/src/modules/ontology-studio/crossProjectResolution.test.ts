import { afterEach, describe, expect, it } from "vitest";

import { setApiFetchTransport } from "@/api/client";
import {
  translateMessage,
  type MessageDescriptor,
  type MessageValues,
} from "@/lib/i18n";
import type { EntityResolutionDecision } from "@/modules/admin/entityResolutionTypes";
import type { RelationshipTypeDetail } from "./schemaApi";
import {
  PROJECT_SCOPE,
  crossProjectLinkKinds,
  crossProjectOutcome,
  crossProjectRequest,
  crossProjectTargetId,
  isLinkResult,
  scopeComplete,
} from "./crossProjectResolution";
import {
  crossProjectOutcomeText,
  decisionConfirmation,
  decisionOutcome,
} from "./resolutionDecisionCopy";
import {
  decideResolutionCandidate,
  startResolutionRun,
} from "./resolutionWorkbenchApi";

afterEach(() => setApiFetchTransport(null));

const crossDecision = {
  id: "decision-1",
  source_entity_id: "io-ana",
  candidate_entity_id: "acme-ana",
  source_entity_snapshot: { canonical_name: "Ana Ruiz" },
  candidate_entity_snapshot: { canonical_name: "Ana Ruiz (Acme)" },
  source_kind: "cross_project_link",
  prediction_metadata: { target_project_id: "acmestats" },
} as unknown as EntityResolutionDecision;

// The copy helpers take the provider's translator; this is its English fallback.
const t = ((message: string | MessageDescriptor, values?: MessageValues) => {
  const descriptor =
    typeof message === "string" ? { id: message, defaultMessage: message } : message;
  return translateMessage({}, {}, descriptor.id, descriptor.defaultMessage, values);
}) as Parameters<typeof decisionOutcome>[4];

function linkType(
  overrides: Partial<RelationshipTypeDetail>,
): RelationshipTypeDetail {
  return {
    id: "type",
    name: "same_person_as",
    display_name: "Same person as",
    description: null,
    from_entity_type: "person",
    to_entity_type: "person",
    cardinality: "many_to_many",
    properties: [],
    predicate_aliases: null,
    inference_enabled: false,
    inference_policy: null,
    deprecated_at: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    from_type_project_id: null,
    to_type_project_id: "acmestats",
    ...overrides,
  };
}

describe("cross-project decisions", () => {
  it("names the other project only for cross-project rows", () => {
    expect(crossProjectTargetId(crossDecision)).toBe("acmestats");
    expect(
      crossProjectTargetId({ ...crossDecision, source_kind: "name_trigram" }),
    ).toBeNull();
    expect(
      crossProjectTargetId({ ...crossDecision, prediction_metadata: {} }),
    ).toBeNull();
  });

  it("accepts a link by keeping this project's record", async () => {
    const calls: { path: string; body: unknown }[] = [];
    const linked = {
      type: "link_result",
      decision: { ...crossDecision, status: "rejected" },
      relationship_id: "rel-1",
      from_entity_id: "io-ana",
      to_entity_id: "acme-ana",
      relationship_type: "same_person_as",
    };
    setApiFetchTransport(async (path, init) => {
      calls.push({ path, body: JSON.parse(String(init.body)) });
      return Response.json(linked);
    });

    const result = await decideResolutionCandidate(crossDecision, "link");

    expect(isLinkResult(result)).toBe(true);
    expect(calls).toEqual([
      {
        path: "/admin/entity-resolution-decisions/decision-1/accept",
        body: { keeper_entity_id: "io-ana" },
      },
    ]);
    expect(decisionOutcome(result, crossDecision, "link", "AcmeStats", t)).toEqual({
      saved: "Linked to Ana Ruiz (Acme) in AcmeStats",
      notice: "Linked to Ana Ruiz (Acme) in AcmeStats",
    });
  });

  it("rejects a cross-project pair through the ordinary reject route", async () => {
    const calls: string[] = [];
    setApiFetchTransport(async (path) => {
      calls.push(path);
      return Response.json({ ...crossDecision, status: "rejected" });
    });

    const result = await decideResolutionCandidate(crossDecision, "reject");

    expect(calls).toEqual(["/admin/entity-resolution-decisions/decision-1/reject"]);
    expect(isLinkResult(result)).toBe(false);
    expect(decisionOutcome(result, crossDecision, "reject", "AcmeStats", t)).toEqual({
      saved: "Match rejected",
      notice: null,
    });
  });

  it("tells a linked pair from a rejected one once reviewed", () => {
    const linked = { ...crossDecision, status: "rejected", resolved_outcome: "same_entity" } as EntityResolutionDecision;
    const distinct = { ...crossDecision, status: "rejected", resolved_outcome: "distinct" } as EntityResolutionDecision;
    expect(crossProjectOutcome(linked)).toBe("linked");
    expect(crossProjectOutcome(distinct)).toBe("not_the_same");
    expect(crossProjectOutcome({ ...linked, status: "proposed" })).toBeNull();
    expect(crossProjectOutcome({ ...linked, source_kind: "name_trigram" })).toBeNull();
    expect(crossProjectOutcomeText(linked, "AcmeStats", t)).toBe("Linked in AcmeStats");
    expect(crossProjectOutcomeText(distinct, "AcmeStats", t)).toBe("Not the same");
  });

  it("asks before linking and says nothing is merged", () => {
    const copy = decisionConfirmation(crossDecision, "link", "AcmeStats", t);
    expect(copy.confirmLabel).toBe("Link records");
    expect(copy.description).toContain("link Ana Ruiz to Ana Ruiz (Acme) in AcmeStats");
    expect(copy.description).toContain("Neither record is merged");
  });
});

describe("starting a run against another project", () => {
  it("offers only active link kinds from this type into the chosen project", () => {
    const kinds = crossProjectLinkKinds(
      [
        linkType({ id: "ok" }),
        linkType({ id: "deprecated", deprecated_at: "2026-11-02T00:00:00Z" }),
        linkType({ id: "elsewhere", to_type_project_id: "broadcast" }),
        linkType({ id: "same-project", to_type_project_id: null }),
        linkType({ id: "wrong-type", from_entity_type: "team" }),
        linkType({ id: "inbound", from_type_project_id: "acmestats" }),
      ],
      "person",
      "acmestats",
    );
    expect(kinds.map((kind) => kind.id)).toEqual(["ok"]);
  });

  it("sends the target only once a project and link kind are chosen", () => {
    expect(crossProjectRequest(PROJECT_SCOPE)).toBeNull();
    expect(scopeComplete(PROJECT_SCOPE)).toBe(true);
    const half = { ...PROJECT_SCOPE, other: true, targetProjectId: "acmestats" };
    expect(scopeComplete(half)).toBe(false);
    expect(crossProjectRequest(half)).toBeNull();
    const full = { ...half, linkRelationshipType: "same_person_as", linkLabel: "Same person as" };
    expect(scopeComplete(full)).toBe(true);
    expect(crossProjectRequest(full)).toEqual({
      targetProjectId: "acmestats",
      linkRelationshipType: "same_person_as",
    });
  });

  it("posts target_project_id and link_relationship_type with the run", async () => {
    const bodies: unknown[] = [];
    setApiFetchTransport(async (_path, init) => {
      bodies.push(JSON.parse(String(init.body)));
      return Response.json({ id: "run-1" });
    });

    await startResolutionRun("io", "contract-1", {
      targetProjectId: "acmestats",
      linkRelationshipType: "same_person_as",
    });
    await startResolutionRun("io", "contract-1");

    expect(bodies).toEqual([
      {
        project_id: "io",
        contract_id: "contract-1",
        apply_auto_merge: true,
        target_project_id: "acmestats",
        link_relationship_type: "same_person_as",
      },
      { project_id: "io", contract_id: "contract-1", apply_auto_merge: true },
    ]);
  });
});
