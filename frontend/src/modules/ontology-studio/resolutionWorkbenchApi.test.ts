import { afterEach, describe, expect, it } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import type { EntityResolutionDecision } from "@/modules/admin/entityResolutionTypes";

import {
  constraintError,
  contractPayload,
  draftFromContract,
  decideResolutionCandidate,
  type ResolutionContract,
} from "./resolutionWorkbenchApi";

afterEach(() => setApiFetchTransport(null));

describe("resolution review responses", () => {
  const decision = {
    id: "review-decision", source_entity_id: "left", candidate_entity_id: "right",
  } as EntityResolutionDecision;

  it.each(["keep_source", "keep_candidate", "reject"] as const)(
    "returns the committed receipt after one %s request",
    async (choice) => {
      const calls: { path: string; body: unknown }[] = [];
      const action = choice === "reject" ? "reject" : "accept";
      const receipt = {
        type: "committed_action", decision_id: decision.id, action, results_withheld: true,
      };
      setApiFetchTransport(async (path, init) => {
        calls.push({ path, body: JSON.parse(String(init.body)) });
        return Response.json(receipt);
      });
      expect(await decideResolutionCandidate(decision, choice)).toEqual(receipt);
      expect(calls).toEqual([{
        path: `/admin/entity-resolution-decisions/${decision.id}/${action}`,
        body: choice === "reject" ? {} : {
          keeper_entity_id: choice === "keep_source" ? "left" : "right",
        },
      }]);
    },
  );

  it("preserves pre-commit denial without retrying or reporting success", async () => {
    let calls = 0;
    setApiFetchTransport(async () => {
      calls++;
      return Response.json({ detail: "Review access changed" }, { status: 403 });
    });
    await expect(decideResolutionCandidate(decision, "keep_source"))
      .rejects.toThrow("Review access changed");
    expect(calls).toBe(1);
  });
});

function contract(
  overrides: Partial<ResolutionContract> = {},
): ResolutionContract {
  return {
    id: "contract-1",
    project_id: "project-1",
    entity_type_name: "Team",
    version: 4,
    enabled: true,
    strategy: "probabilistic_auto",
    resolution_profile: "hybrid_semantic",
    resolution_profile_manifest: {},
    hard_identifier_namespaces: ["league_team_id"],
    weak_identifier_namespaces: ["abbreviation"],
    composite_key_config: {},
    splink_blocking_config: {},
    splink_comparison_config: {},
    cannot_link_rules: [],
    qa_sample_size: 250,
    auto_apply_confidence: 0.8,
    review_mode: "llm",
    created_at: "2026-08-27T00:00:00Z",
    updated_at: "2026-08-27T00:00:00Z",
    ...overrides,
  };
}

describe("resolution workbench contract model", () => {
  it("hydrates every user-editable project-wide policy field", () => {
    expect(draftFromContract(contract())).toEqual({
      cannotLinkRules: [],
      strategy: "probabilistic_auto",
      resolutionProfile: "hybrid_semantic",
      hardIdentifiers: ["league_team_id"],
      weakIdentifiers: ["abbreviation"],
      qaSampleSize: 250,
      autoApplyConfidence: 0.8,
      reviewMode: "llm",
      enabled: true,
      scoringMethod: "codex",
      comparisonFields: [],
      configuredModelId: "",
      configuredServedModelId: "",
      configuredModelVersionId: "",
      configuredDeploymentId: "",
      configuredModelCardId: "",
      configuredModelRenderVersion: 1,
    });
  });

  it("creates a project-and-entity-type contract without a source", () => {
    const payload = contractPayload(
      "project-1",
      "Team",
      draftFromContract(contract()),
    );

    expect(payload.project_id).toBe("project-1");
    expect(payload.entity_type_name).toBe("Team");
    expect(payload).not.toHaveProperty("source_asset_id");
    expect(payload.activation_gate_config).toMatchObject({
      enabled: true,
      fail_on_candidate_truncation: true,
    });
    expect(payload.metadata_json).toEqual({
      resolution_scoring_method: "codex",
      configured_from: "resolution_workbench",
    });
  });

  it("persists a disabled policy using the backend strategy contract", () => {
    const draft = draftFromContract(contract());
    draft.enabled = false;

    const payload = contractPayload("project-1", "Team", draft);
    expect(payload.strategy).toBe("disabled");
    expect(payload.hard_identifier_namespaces).toEqual([]);
    expect(payload.weak_identifier_namespaces).toEqual([]);
    expect(payload.activation_gate_config).toEqual({});
  });

  it("preserves the configured Fellegi-Sunter formula as explicit metadata", () => {
    const existing = contract({
      metadata_json: {
        binary_fs_scorer: {
          enabled: true,
          comparisons: [
            { field: "team_name", match_weight: 2.5 },
            { field: "league", exact_only: true },
          ],
          prior_match_probability: 0.04,
        },
      },
    });
    const draft = draftFromContract(existing);
    draft.autoApplyConfidence = 0.97;

    const payload = contractPayload(
      "project-1",
      "Team",
      draft,
      existing.metadata_json,
    );
    expect(draft.scoringMethod).toBe("fellegi_sunter");
    expect(payload.metadata_json).toMatchObject({
      binary_fs_scorer: {
        enabled: true,
        comparisons: [
          { field: "team_name", match_weight: 2.5 },
          { field: "league", exact_only: true },
        ],
        match_threshold: 0.97,
        prior_match_probability: 0.04,
      },
    });
  });

  it("pins a configured scorer model and removes stale formula metadata", () => {
    const draft = draftFromContract(contract());
    draft.scoringMethod = "configured_model";
    draft.configuredModelId = "model-asset-1";
    draft.configuredServedModelId = "m3-distill-prod-v1";
    draft.configuredModelVersionId = "model-version-2";
    draft.configuredDeploymentId = "deployment-3";
    draft.configuredModelCardId = "model-card-4";
    draft.configuredModelRenderVersion = 3;

    const payload = contractPayload("project-1", "Team", draft, {
      binary_fs_scorer: { enabled: true },
    });
    expect(payload.metadata_json).toMatchObject({
      resolution_scoring_method: "configured_model",
      learned_scorer_model_asset_id: "model-asset-1",
      learned_scorer_served_model_id: "m3-distill-prod-v1",
      learned_scorer_model_version_id: "model-version-2",
      learned_scorer_deployment_id: "deployment-3",
      learned_scorer_model_card_id: "model-card-4",
      learned_scorer_render_version: 3,
    });
    expect(payload.metadata_json).not.toHaveProperty("binary_fs_scorer");
  });

  it("keeps legacy configured scorers visible until a Model Asset is pinned", () => {
    const draft = draftFromContract(
      contract({
        metadata_json: {
          learned_scorer_model_path: "m3-distill-prod-v1",
        },
      }),
    );

    expect(draft.scoringMethod).toBe("configured_model");
    expect(draft.configuredModelId).toBe("");
  });
});

it("preserves cannot-link rules and independent FS thresholds when editing setup", () => {
  const original = contract();
  original.cannot_link_rules = [
    {
      kind: "conflicting_property",
      path: "gender",
      required: true,
      value_aliases: { women: "female" },
    },
  ];
  original.metadata_json = {
    binary_fs_scorer: {
      enabled: true,
      comparisons: [{ field: "gender", close_threshold: null }],
      match_threshold: 0.999,
      non_match_threshold: 1e-9,
    },
  };
  const draft = draftFromContract(original);
  const payload = contractPayload(
    "project",
    "team",
    draft,
    original.metadata_json,
  );
  expect(payload.cannot_link_rules).toEqual(original.cannot_link_rules);
  expect((payload.metadata_json as Record<string, unknown>).binary_fs_scorer).toMatchObject({
    match_threshold: 0.999,
    non_match_threshold: 1e-9,
  });
  draft.cannotLinkRules[0].required = false;
  expect(original.cannot_link_rules[0].required).toBe(true);
});


it("validates incomplete constraint fields and aliases without changing saved rules", () => {
  expect(constraintError([{kind:"conflicting_property",path:" "}])).toBeTruthy();
  expect(constraintError([{kind:"conflicting_property",path:"gender",value_aliases:{women:""}}])).toBeTruthy();
  expect(constraintError([{kind:"conflicting_property",path:["gender"],value_aliases:{women:"female"}}])).toBeNull();
  expect(constraintError([{kind:"protected_pair", source_id:"source"}])).toBeNull();
});
