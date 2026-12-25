import type { LocalizedText } from "@/lib/i18n";
import { formatNumber } from "@/lib/format";
import { defineText, defineSourceText, localizeText } from "@/lib/i18n";

import type {
  CompletenessAsset,
  ContractDraft,
  CoverageStatus,
  ProfileStatus,
  ResolutionMode,
} from "./types";

export const DEFAULT_CONTRACT_DRAFT: ContractDraft = {
  mode: "entities_only",
  entityProjectionMode: "mapping",
  resolutionMode: "probabilistic_auto",
  reviewMode: "manual",
  entityTypeScope: "selected",
  relationshipTypeScope: "selected",
  allowedEntityTypes: [],
  allowedRelationshipTypes: [],
};

export function normalizeResolutionMode(value: unknown): ResolutionMode {
  // "disabled" is expressed via Contract mode, not the Resolution dropdown (which has
  // no "disabled" option). Map a stored-disabled strategy to the default so the
  // dropdown's shown value matches the draft -- otherwise the <select> silently
  // displays "Automatic scoring" while the draft keeps "disabled", and that stale
  // "disabled" then persists when the contract is enabled.
  return value === "deterministic_only" ||
    value === "probabilistic_auto" ||
    value === "qa_sample"
    ? value
    : "probabilistic_auto";
}

export function resolutionPayloadForDraft(
  projectId: string,
  entityTypeName: string,
  draft: Pick<
    ContractDraft,
    "mode" | "resolutionMode" | "autoApplyConfidence" | "reviewMode"
  >,
  configuredFrom: string,
) {
  const strategy: ResolutionMode =
    draft.mode === "disabled" ? "disabled" : draft.resolutionMode;
  const payload: {
    project_id: string;
    entity_type_name: string;
    strategy: ResolutionMode;
    auto_apply_confidence?: number;
    review_mode?: string;
    metadata_json: { configured_from: string };
  } = {
    project_id: projectId,
    entity_type_name: entityTypeName,
    strategy,
    metadata_json: {
      configured_from: configuredFrom,
    },
  };
  // Only send the gate when the user set it, so an untouched draft leaves each
  // contract's stored value alone (the backend coalesces an omitted value).
  if (draft.autoApplyConfidence !== undefined) {
    payload.auto_apply_confidence = draft.autoApplyConfidence;
  }
  // Only send review_mode when the draft set it, so an untouched draft leaves
  // each contract's stored value alone (the backend coalesces an omitted value).
  if (draft.reviewMode !== undefined) {
    payload.review_mode = draft.reviewMode;
  }
  return payload;
}

export function statusLabel(value: string): string {
  return value.replace(/_/g, " ");
}

// User-facing labels for resolution strategies. The internal value
// `probabilistic_auto` predates the categorical LLM cutover, so never surface it raw.
const RESOLUTION_MODE_LABELS: Record<string, LocalizedText> = {
  probabilistic_auto: defineText("Automatic (LLM)"),
  qa_sample: defineText("Review sample"),
  deterministic_only: defineText("Identifier match"),
  disabled: defineText("Disabled"),
};

export function resolutionModeLabel(mode: string): string {
  return localizeText(RESOLUTION_MODE_LABELS[mode] ?? statusLabel(mode));
}

export function hasConfiguredEntityProjection(
  asset: CompletenessAsset,
): boolean {
  return (
    asset.required_components.includes("entity_projection_config") &&
    !asset.missing_contract_items.includes("entity_projection_config")
  );
}

export function projectorLabel(asset: CompletenessAsset): string {
  if (asset.mapping_count > 0) {
    return `${formatNumber(asset.mapping_count)} ${
      asset.mapping_count === 1 ? "mapping" : defineSourceText("mappings")
    }`;
  }
  if (
    asset.asset_kind === "datatable" &&
    hasConfiguredEntityProjection(asset)
  ) {
    return defineSourceText("Row agent");
  }
  return "-";
}

export function sortCompletenessAssets(
  assets: CompletenessAsset[],
): CompletenessAsset[] {
  const rank: Record<CoverageStatus, number> = {
    blocked: 0,
    failed: 1,
    contract_incomplete: 2,
    needs_review: 3,
    stale: 4,
    running: 5,
    never_materialized: 6,
    missing_mapping: 7,
    partial: 8,
    disabled: 9,
    up_to_date: 10,
  };
  return [...assets].sort(
    (a, b) => rank[a.status] - rank[b.status] || a.name.localeCompare(b.name),
  );
}

export const PROFILE_CLASS: Record<ProfileStatus, string> = {
  missing: "text-muted-foreground",
  stale: "text-amber-700 dark:text-amber-300",
  current: "text-emerald-700 dark:text-emerald-300",
  unknown: "text-muted-foreground",
};
