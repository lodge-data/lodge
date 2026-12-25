import { apiFetch } from "@/api/client";
import type {
  EntityResolutionContract,
  EntityResolutionDecision,
  EntityResolutionDecisionStats,
  EntityResolutionRun,
  ResolutionStrategy,
} from "@/modules/admin/entityResolutionTypes";
import type {
  CrossProjectRunTarget,
  LinkedResolutionReview,
} from "./crossProjectResolution";

export type ResolutionProfile =
  | "structured_deterministic"
  | "structured_probabilistic"
  | "hybrid_semantic"
  | "agentic_comprehensive";

export type ResolutionScoringMethod =
  "deterministic" | "fellegi_sunter" | "configured_model" | "codex";

export interface ResolutionScoringModel {
  id: string;
  display_name: string;
  render_version: number;
  served_model_id: string;
  model_version_id: string;
  deployment_id: string;
  model_card_id: string;
  is_default: boolean;
  status: "ready";
}

export interface ResolutionScoringOptions {
  formula_available: boolean;
  identifier_namespaces: string[];
  configured_models: ResolutionScoringModel[];
  configured_model_status: "ready" | "not_configured" | "unavailable";
}

export interface ResolutionContract extends EntityResolutionContract {
  resolution_profile: ResolutionProfile;
  resolution_profile_manifest: {
    display_name?: string;
    description?: string;
    cost_tier?: string;
    latency_tier?: string;
    quality_posture?: string;
  };
  splink_blocking_config: Record<string, unknown>;
  splink_comparison_config: Record<string, unknown>;
  cannot_link_rules: Record<string, unknown>[];
  metadata_json?: Record<string, unknown>;
}

export interface ResolutionContractDraft {
  cannotLinkRules: Record<string, unknown>[];
  strategy: ResolutionStrategy;
  resolutionProfile: ResolutionProfile;
  hardIdentifiers: string[];
  weakIdentifiers: string[];
  qaSampleSize: number;
  autoApplyConfidence: number;
  reviewMode: "manual" | "llm";
  enabled: boolean;
  scoringMethod: ResolutionScoringMethod;
  comparisonFields: string[];
  configuredModelId: string;
  configuredServedModelId: string;
  configuredModelVersionId: string;
  configuredDeploymentId: string;
  configuredModelCardId: string;
  configuredModelRenderVersion: number;
}

export const DEFAULT_RESOLUTION_DRAFT: ResolutionContractDraft = {
  cannotLinkRules: [],
  strategy: "probabilistic_auto",
  resolutionProfile: "structured_probabilistic",
  hardIdentifiers: [],
  weakIdentifiers: [],
  qaSampleSize: 200,
  autoApplyConfidence: 0,
  reviewMode: "manual",
  enabled: true,
  scoringMethod: "deterministic",
  comparisonFields: [],
  configuredModelId: "",
  configuredServedModelId: "",
  configuredModelVersionId: "",
  configuredDeploymentId: "",
  configuredModelCardId: "",
  configuredModelRenderVersion: 1,
};

function objectValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function draftFromContract(
  contract: ResolutionContract | null,
): ResolutionContractDraft {
  if (!contract) return DEFAULT_RESOLUTION_DRAFT;
  const strategy =
    contract.strategy === "disabled"
      ? contract.resolution_profile === "structured_deterministic"
        ? "deterministic_only"
        : "probabilistic_auto"
      : contract.strategy;
  const metadata = contract.metadata_json ?? {};
  const binaryFormula = objectValue(metadata.binary_fs_scorer);
  const configuredModelId = String(
    metadata.learned_scorer_model_asset_id ?? "",
  ).trim();
  const legacyConfiguredModel = String(
    metadata.learned_scorer_model_path ?? "",
  ).trim();
  const scoringMethod: ResolutionScoringMethod =
    configuredModelId ||
    legacyConfiguredModel ||
    metadata.resolution_scoring_method === "configured_model"
      ? "configured_model"
      : binaryFormula.enabled === true
        ? "fellegi_sunter"
        : contract.resolution_profile === "structured_deterministic"
          ? "deterministic"
          : "codex";
  return {
    cannotLinkRules: structuredClone(contract.cannot_link_rules ?? []),
    strategy,
    resolutionProfile: contract.resolution_profile,
    hardIdentifiers: contract.hard_identifier_namespaces,
    weakIdentifiers: contract.weak_identifier_namespaces,
    qaSampleSize: contract.qa_sample_size,
    autoApplyConfidence: contract.auto_apply_confidence ?? 0,
    reviewMode: contract.review_mode === "llm" ? "llm" : "manual",
    enabled: contract.enabled,
    scoringMethod,
    comparisonFields: Array.isArray(binaryFormula.comparisons)
      ? binaryFormula.comparisons
          .map((item) => String(objectValue(item).field ?? "").trim())
          .filter(Boolean)
      : [],
    configuredModelId,
    configuredServedModelId: String(
      metadata.learned_scorer_served_model_id ?? "",
    ).trim(),
    configuredModelVersionId: String(
      metadata.learned_scorer_model_version_id ?? "",
    ).trim(),
    configuredDeploymentId: String(
      metadata.learned_scorer_deployment_id ?? "",
    ).trim(),
    configuredModelCardId: String(
      metadata.learned_scorer_model_card_id ?? "",
    ).trim(),
    configuredModelRenderVersion: Number(
      metadata.learned_scorer_render_version ?? 1,
    ),
  };
}

export function contractPayload(
  projectId: string,
  entityTypeName: string,
  draft: ResolutionContractDraft,
  metadata: Record<string, unknown> = {},
) {
  const active = draft.enabled;
  const nextMetadata = { ...metadata };
  delete nextMetadata.binary_fs_scorer;
  delete nextMetadata.learned_scorer_model_path;
  delete nextMetadata.learned_scorer_model_asset_id;
  delete nextMetadata.learned_scorer_served_model_id;
  delete nextMetadata.learned_scorer_model_version_id;
  delete nextMetadata.learned_scorer_deployment_id;
  delete nextMetadata.learned_scorer_model_card_id;
  delete nextMetadata.learned_scorer_render_version;
  delete nextMetadata.learned_scorer_prompt_contract;
  delete nextMetadata.learned_scorer_meta_sha256;
  nextMetadata.resolution_scoring_method = draft.scoringMethod;
  if (draft.scoringMethod === "fellegi_sunter") {
    const existingFormula = objectValue(metadata.binary_fs_scorer);
    const existingComparisons = Array.isArray(existingFormula.comparisons)
      ? existingFormula.comparisons.map(objectValue)
      : [];
    const comparisonsByField = new Map(
      existingComparisons
        .map(
          (comparison) =>
            [String(comparison.field ?? "").trim(), comparison] as const,
        )
        .filter(([field]) => Boolean(field)),
    );
    nextMetadata.binary_fs_scorer = {
      ...existingFormula,
      enabled: true,
      acknowledged_binary_entity_type: true,
      comparisons: draft.comparisonFields.map(
        (field) => comparisonsByField.get(field) ?? { field },
      ),
      match_threshold:
        existingFormula.match_threshold ?? (draft.autoApplyConfidence || 0.99),
      non_match_threshold:
        existingFormula.non_match_threshold ??
        Math.min(0.49, Math.max(0.01, 1 - (draft.autoApplyConfidence || 0.99))),
    };
  } else if (draft.scoringMethod === "configured_model") {
    nextMetadata.learned_scorer_model_asset_id = draft.configuredModelId;
    nextMetadata.learned_scorer_served_model_id = draft.configuredServedModelId;
    nextMetadata.learned_scorer_model_version_id =
      draft.configuredModelVersionId;
    nextMetadata.learned_scorer_deployment_id = draft.configuredDeploymentId;
    nextMetadata.learned_scorer_model_card_id = draft.configuredModelCardId;
    nextMetadata.learned_scorer_render_version =
      draft.configuredModelRenderVersion;
  }
  return {
    project_id: projectId,
    entity_type_name: entityTypeName,
    strategy: draft.enabled ? draft.strategy : "disabled",
    resolution_profile:
      draft.scoringMethod === "deterministic"
        ? "structured_deterministic"
        : draft.scoringMethod === "configured_model"
          ? "hybrid_semantic"
          : draft.scoringMethod === "codex"
            ? "agentic_comprehensive"
            : "structured_probabilistic",
    hard_identifier_namespaces: active ? draft.hardIdentifiers : [],
    weak_identifier_namespaces: active ? draft.weakIdentifiers : [],
    cannot_link_rules: draft.cannotLinkRules,
    qa_sample_size: draft.qaSampleSize,
    auto_apply_confidence: draft.autoApplyConfidence,
    review_mode: draft.reviewMode,
    enabled: draft.enabled,
    activation_gate_config: active
      ? {
          enabled: true,
          fail_on_candidate_truncation: true,
          max_hard_identifier_conflicts: 0,
          max_divergent_composite_key_blocks: 0,
          max_divergent_duplicate_block_size: 25,
          max_duplicate_block_size: 200,
          max_candidate_pairs_considered: 10_000_000,
        }
      : {},
    metadata_json: {
      ...nextMetadata,
      configured_from: "resolution_workbench",
    },
  };
}

export function getResolutionScoringOptions(
  projectId: string,
  entityTypeName: string,
  signal?: AbortSignal,
): Promise<ResolutionScoringOptions> {
  const params = new URLSearchParams({
    project_id: projectId,
    entity_type_name: entityTypeName,
  });
  return apiFetch(
    `/admin/entity-resolution-contracts/scoring-options?${params}`,
    { signal },
  );
}

export function listResolutionContracts(
  projectId: string,
  entityTypeName?: string,
  signal?: AbortSignal,
): Promise<ResolutionContract[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    include_disabled: "true",
  });
  if (entityTypeName) params.set("entity_type_name", entityTypeName);
  return apiFetch(`/admin/entity-resolution-contracts?${params}`, { signal });
}

export function saveResolutionContract(input: {
  projectId: string;
  entityTypeName: string;
  contract: ResolutionContract | null;
  draft: ResolutionContractDraft;
}): Promise<ResolutionContract> {
  const payload = contractPayload(
    input.projectId,
    input.entityTypeName,
    input.draft,
    input.contract?.metadata_json,
  );
  if (!input.contract) {
    return apiFetch("/admin/entity-resolution-contracts", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }
  const update: Partial<typeof payload> = { ...payload };
  delete update.project_id;
  delete update.entity_type_name;
  return apiFetch(`/admin/entity-resolution-contracts/${input.contract.id}`, {
    method: "PATCH",
    body: JSON.stringify(update),
  });
}

export function listResolutionRuns(
  projectId: string,
  entityTypeName: string,
  signal?: AbortSignal,
): Promise<EntityResolutionRun[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    limit: "20",
  });
  return apiFetch<EntityResolutionRun[]>(
    `/admin/entity-resolution-runs?${params}`,
    { signal },
  ).then((runs) =>
    runs.filter((run) => run.entity_type_name === entityTypeName),
  );
}

export function startResolutionRun(
  projectId: string,
  contractId: string,
  crossProject: CrossProjectRunTarget | null = null,
): Promise<EntityResolutionRun> {
  return apiFetch("/admin/entity-resolution-runs", {
    method: "POST",
    body: JSON.stringify({
      project_id: projectId,
      contract_id: contractId,
      apply_auto_merge: true,
      ...(crossProject
        ? {
            target_project_id: crossProject.targetProjectId,
            link_relationship_type: crossProject.linkRelationshipType,
          }
        : {}),
    }),
  });
}

export function cancelResolutionRun(runId: string): Promise<void> {
  return apiFetch(`/admin/entity-resolution-runs/${runId}/cancel`, {
    method: "POST",
  });
}

export function listResolutionDecisions(
  projectId: string,
  entityTypeName: string,
  status: string,
  signal?: AbortSignal,
  offset = 0,
): Promise<EntityResolutionDecision[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    entity_type: entityTypeName,
    status,
    limit: "50",
    offset: String(offset),
  });
  return apiFetch(`/admin/entity-resolution-decisions?${params}`, { signal });
}

export function getResolutionDecisionStats(
  projectId: string,
  signal?: AbortSignal,
): Promise<EntityResolutionDecisionStats> {
  return apiFetch(
    `/admin/entity-resolution-decisions/stats?project_id=${projectId}`,
    { signal },
  );
}

export type CommittedReviewReceipt = {
  type: "committed_action";
  decision_id: string;
  action: "accept" | "reject" | "specialize";
  results_withheld: true;
};

export type ResolutionDecisionResult =
  | EntityResolutionDecision
  | { decision: EntityResolutionDecision }
  | CommittedReviewReceipt
  | LinkedResolutionReview;

/**
 * ``link`` accepts a cross-project decision: the server links this project's
 * record (the source) to the other project's record instead of merging.
 */
export function decideResolutionCandidate(
  decision: EntityResolutionDecision,
  action: "keep_source" | "keep_candidate" | "link" | "reject",
): Promise<ResolutionDecisionResult> {
  const rejecting = action === "reject";
  const keeperEntityId =
    action === "keep_candidate"
      ? decision.candidate_entity_id
      : decision.source_entity_id;
  if (!rejecting && !keeperEntityId) {
    return Promise.reject(
      new Error("The selected keeper entity is unavailable."),
    );
  }
  return apiFetch(
    `/admin/entity-resolution-decisions/${decision.id}/${rejecting ? "reject" : "accept"}`,
    {
      method: "POST",
      body: JSON.stringify(
        rejecting ? {} : { keeper_entity_id: keeperEntityId },
      ),
    },
  );
}

export function repairResolutionCandidate(
  decision: EntityResolutionDecision,
): Promise<void> {
  return apiFetch(`/admin/entity-resolution-decisions/${decision.id}/repair`, {
    method: "POST",
    body: JSON.stringify({
      note: "Operator separated the entities in the Resolution Workbench.",
    }),
  });
}

export function constraintError(rules: Record<string, unknown>[]): string | null {
  for (const rule of rules) {
    if (rule.kind !== "conflicting_property") continue;
    const path = Array.isArray(rule.path)
      ? rule.path.join(".")
      : String(rule.path ?? "");
    if (!path.trim()) return "Choose a field for every rule.";
    for (const [from, to] of Object.entries(
      (rule.value_aliases ?? {}) as Record<string, string>,
    )) {
      if (!from.trim() || !String(to).trim())
        return "Complete or remove each equivalent value.";
    }
  }
  return null;
}
