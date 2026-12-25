import { defineText, getActiveLocale } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type ResolutionStrategy =
  "disabled" | "deterministic_only" | "probabilistic_auto" | "qa_sample";

// The categorical adjudication verdict carried on a decision. Resolution emits
// one of the five categorical outcomes; the offline review adjudicator still
// writes the shorthand merge/distinct/unsure trio. Both map onto one tone.
export type ResolutionVerdict =
  | "merge"
  | "distinct"
  | "unsure"
  | "same_entity"
  | "specialization_left_to_right"
  | "specialization_right_to_left"
  | "insufficient_context";

export type VerdictTone = "same" | "distinct" | "specialization" | "review";

export function resolutionVerdictDisplay(verdict: string): {
  label: LocalizedText;
  tone: VerdictTone;
} {
  switch (verdict) {
    case "merge":
    case "same_entity":
      return { label: defineText("same entity"), tone: "same" };
    case "distinct":
      return { label: defineText("distinct"), tone: "distinct" };
    case "specialization_left_to_right":
    case "specialization_right_to_left":
      return { label: defineText("specialization"), tone: "specialization" };
    default:
      // "unsure", "insufficient_context", or any unrecognized verdict.
      return { label: defineText("insufficient context"), tone: "review" };
  }
}

export interface CompositeKeyComponent {
  kind: string;
  path?: string[];
  namespace?: string;
  relationship_type?: string;
}

export interface CompositeKey {
  name: string;
  role?: string;
  scope?: string;
  components?: CompositeKeyComponent[];
}

export interface CompositeKeyConfig {
  keys?: CompositeKey[];
}

export interface EntityResolutionContract {
  id: string;
  project_id: string;
  entity_type_name: string;
  version: number;
  enabled: boolean;
  strategy: ResolutionStrategy;
  hard_identifier_namespaces: string[];
  weak_identifier_namespaces: string[];
  composite_key_config?: CompositeKeyConfig;
  qa_sample_size: number;
  auto_apply_confidence?: number;
  review_mode?: string;
  created_at: string;
  updated_at: string;
}

// Live stage progress written by the resolution worker while a run executes.
// Empty ({}) until the worker picks the run up.
export interface EntityResolutionRunProgress {
  stage?: string;
  stage_index?: number;
  stage_total?: number;
  detail?: {
    pass_number?: number;
    pairs_scored?: number;
    pairs_total?: number;
    entities_embedded?: number;
    entities_total?: number;
    operation?: string;
    operation_label?: string;
    operation_completed?: number;
    operation_total?: number;
    operation_unit?: string;
    operation_started_at?: string;
  };
  updated_at?: string;
}

export interface EntityResolutionRun {
  id: string;
  project_id: string;
  contract_id: string;
  contract_version: number;
  entity_type_name: string;
  status: string;
  engine: string;
  counts: Record<string, unknown>;
  progress: EntityResolutionRunProgress;
  metadata_json?: {
    resolution_cycle?: { state?: string; passes?: ResolutionPass[] };
  };
  error_text: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EntityResolutionDecision {
  id: string;
  entity_type_name: string;
  source_entity_id: string | null;
  candidate_entity_id: string | null;
  source_entity_snapshot: Record<string, unknown>;
  candidate_entity_snapshot: Record<string, unknown>;
  source_kind: string;
  evidence_label: string;
  evidence_value: string;
  status: string;
  protected: boolean;
  winner_entity_id: string | null;
  decision_note: string | null;
  predicted_outcome: ResolutionVerdict | null;
  predicted_confidence: number | null;
  prediction_metadata: Record<string, unknown>;
  resolved_outcome: ResolutionVerdict | null;
  resolution_disposition:
    "auto_applied" | "confirmed" | "corrected" | "manual" | null;
  reversible: boolean;
  score?: number | null;
  action?: string | null;
  explanation?: string | null;
  evidence?: {
    adjudication?: {
      verdict?: ResolutionVerdict;
      rationale?: string;
      model?: string;
      state?: string;
    };
  } | null;
}

export interface EntityResolutionDecisionStats {
  by_status: Record<string, number>;
  proposed_by_type: Record<string, number>;
  /** Most advanced unfinished run status per type; absent when none. */
  active_runs_by_type: Record<string, string>;
}

export interface ReviewPackageActionRow {
  package_id: string;
  decision_id: string;
  action: string;
  entity_type?: string | null;
  keeper_entity_id?: string | null;
  confidence?: number | null;
  rationale?: string | null;
  note?: string | null;
}

export interface ReviewPackageActionImportResult {
  schema: string;
  created_at: string;
  batch_id: string | null;
  applied: boolean;
  stats: Record<string, number>;
  errors: Array<Record<string, unknown>>;
  verdict: string;
}

export interface ReviewPackageActionPlanResult {
  schema: string;
  created_at: string;
  package_id: string;
  actions: ReviewPackageActionRow[];
  stats: Record<string, number>;
  errors: Array<Record<string, unknown>>;
  verdict: string;
}

export const STRATEGY_OPTIONS: Array<{
  value: ResolutionStrategy;
  label: LocalizedText;
  help: LocalizedText;
}> = [
  {
    value: "probabilistic_auto",
    label: defineText("Automatic duplicate detection"),
    help: defineText(
      "Scores likely duplicates and can merge high-confidence matches.",
    ),
  },
  {
    value: "qa_sample",
    label: defineText("Review sample only"),
    help: defineText(
      "Finds candidates for quality review without broad auto-merge.",
    ),
  },
  {
    value: "deterministic_only",
    label: defineText("Identifier match only"),
    help: defineText(
      "Merges only when a trusted hard identifier proves identity.",
    ),
  },
  {
    value: "disabled",
    label: defineText("Disabled"),
    help: defineText("Keeps this entity type out of resolution runs."),
  },
];

export const DECISION_STATUS_OPTIONS = [
  { value: "proposed", label: defineText("Proposed") },
  { value: "rejected", label: defineText("Rejected") },
  { value: "accepted", label: defineText("Accepted") },
  { value: "superseded", label: defineText("Superseded") },
] as const;

export function formatDateTime(value: string | null): string {
  if (!value) return "not started";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(getActiveLocale());
}

export function formatCount(
  counts: Record<string, unknown>,
  key: string,
): string {
  const value = counts[key];
  return typeof value === "number"
    ? value.toLocaleString(getActiveLocale())
    : "0";
}

export function snapshotName(snapshot: Record<string, unknown>): string {
  const name = snapshot.canonical_name;
  if (typeof name === "string" && name.trim()) return name;
  const id = snapshot.id;
  return typeof id === "string" ? id.slice(0, 8) : "unknown entity";
}

export function snapshotDetail(snapshot: Record<string, unknown>): string {
  const mentionCount =
    typeof snapshot.mention_count === "number"
      ? `${snapshot.mention_count.toLocaleString(getActiveLocale())} mentions`
      : "mentions unknown";
  const aliases = Array.isArray(snapshot.aliases)
    ? snapshot.aliases.filter(
        (item): item is string => typeof item === "string",
      )
    : [];
  return aliases.length
    ? `${mentionCount} · aliases: ${aliases.slice(0, 3).join(", ")}`
    : mentionCount;
}

export interface ResolutionPass {
  pass_number: number;
  fresh_candidates?: number;
  review?: number;
  cannot_link?: number;
  specialization?: number;
  applied_auto_merges?: number;
  saturated_entities?: number;
}
