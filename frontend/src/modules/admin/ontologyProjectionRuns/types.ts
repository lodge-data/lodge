export interface ProjectOption {
  id: string;
  name: string;
}

export interface ProjectionRunStage {
  stage: string;
  status: string;
  updated_at: string | null;
  message: string | null;
  details: Record<string, unknown>;
}

/** The minimum a stage chip needs; both the lean stages_compact map (via
 * stagesFromCompact) and the detail's full stage objects satisfy it. */
export interface StageChip {
  stage: string;
  status: string;
  message?: string | null;
}

export interface ProjectionRunCounts {
  canonical_entities: number;
  canonical_relationships: number;
  entity_contributions: number;
  relationship_contributions: number;
  property_provenance: number;
  entity_profiles: number;
  proposals: Record<string, number>;
}

export interface ProjectionRunSource {
  asset_kind: string;
  asset_id: string;
  label: string;
  source_materialization_id: string | null;
  source_locator: Record<string, unknown> | null;
}

export interface ProjectionRunProjector {
  projector_id: string;
  projector_key: string;
  label: string;
  stage: string | null;
  target_asset_key: string | null;
  description: string | null;
}

/** Extraction-funnel integers stamped on document extraction runs; all null
 * for runs that never stamped a funnel (non-extraction projectors, legacy). */
export interface ProjectionRunFunnel {
  records_extracted: number | null;
  records_parsed: number | null;
  entities_bound: number | null;
  entities_unbound: number | null;
  relations_parsed: number | null;
  edges_created: number | null;
}

/** The full funnel dict persisted in the run's metadata_json (detail only). */
export interface ProjectionRunFunnelMetadata extends ProjectionRunFunnel {
  relations_extracted?: number;
  relations_dropped_unbound?: number;
  relations_dropped_unresolved?: number;
  denials_recorded?: number;
  edges_flagged_review?: number;
  extraction_state?: string;
  notes?: string;
}

/** Lean list-row shape: no metadata JSON, no stage details, no proof. */
export interface ProjectionRunListItem {
  id: string;
  project_id: string;
  source: ProjectionRunSource;
  policy_id: string | null;
  trigger_kind: string;
  projector: ProjectionRunProjector;
  status: string;
  stages_compact: Record<string, string>;
  counts: ProjectionRunCounts;
  /** False when a finished run never recorded its counts; they read as zeros. */
  counts_stamped: boolean;
  funnel: ProjectionRunFunnel;
  failure_summary: string | null;
  started_at: string;
  completed_at: string | null;
  duration_seconds: number | null;
}

/** Full heavy shape served by GET /admin/ontology/projection-runs/{run_id}. */
export interface ProjectionRunDetailItem {
  id: string;
  project_id: string;
  source: ProjectionRunSource;
  policy_id: string | null;
  trigger_kind: string;
  projector: ProjectionRunProjector;
  write_scope: string;
  actor_id: string | null;
  status: string;
  stages: ProjectionRunStage[];
  counts: ProjectionRunCounts;
  proof: {
    status: string;
    covered_invariant_names: string[];
    failed_invariant_names: string[];
    missing_invariant_names: string[];
    checks: {
      name: string;
      label: string;
      status: string;
      message: string;
    }[];
  };
  failure_summary: string | null;
  failure_samples: string[];
  started_at: string;
  completed_at: string | null;
  duration_seconds: number | null;
  metadata_json: Record<string, unknown>;
}

export interface ProjectionRunsSummary {
  total: number;
  running: number;
  completed: number;
  failed: number;
  completed_with_errors: number;
  other: number;
  latest_started_at: string | null;
}

/** Keyset page: summary/total ride only on the first page (no cursor). */
export interface ProjectionRunsResponse {
  items: ProjectionRunListItem[];
  summary: ProjectionRunsSummary | null;
  total: number | null;
  next_cursor: string | null;
}

export interface ProjectionRunPurgeCounts {
  relationship_contributions: number;
  canonical_relationships: number;
  property_provenance: number;
  graph_fact_proposals_superseded: number;
  graph_fact_proposals_protected: number;
}

export interface ProjectionRunPurgePreview {
  run_id: string;
  project_id: string;
  projector_id: string;
  write_scope: string;
  counts: ProjectionRunPurgeCounts;
  warnings: string[];
}
