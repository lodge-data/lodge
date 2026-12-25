export interface EntitySourceListing {
  document_id?: string | null;
  source_link_id?: string | null;
  asset_kind?: string;
  asset_id?: string;
  locator?: Record<string, unknown> | null;
  association?: "attached" | "extracted";
  url?: string | null;
  title?: string | null;
}

export type EntityResolutionState = "resolved" | "pending" | "ungoverned";

export interface EntityDetail {
  id: string;
  /** ``preview``: drawn from the graph alone. ``summary``: the entity's own
   *  fields are read, its relationship window is still loading. ``hydrated``:
   *  the full detail read. */
  detail_status?: "preview" | "summary" | "hydrated";
  entity_type: string;
  /** The type's registry name, e.g. "Land Bay" for ``land_bay``. */
  entity_type_display_name?: string | null;
  /** The type's chosen icon and color, drawn where the entity has no picture. */
  entity_type_icon?: string | null;
  entity_type_color?: string | null;
  canonical_name: string;
  aliases: string[];
  merged_member_names?: string[];
  properties: Record<string, unknown>;
  profile?: EntityProfile | null;
  property_provenance?: Record<string, PropertyProvenanceSummary>;
  proposal_counts?: Record<string, number>;
  mention_count: number;
  /** Public reads withhold the project's source-document identifiers. */
  source_documents?: string[];
  sources?: EntitySourceListing[];
  resolution_state?: EntityResolutionState;
  context_summary: string;
  metrics: Record<string, number>;
  relationships_window?: {
    limit: number;
    returned: number;
    has_more: boolean;
    total?: number;
  };
  relationships: {
    id?: string;
    direction: string;
    relationship_type: string;
    entity_id: string;
    entity_name: string;
    entity_type: string;
    /** Project of the other record, which may differ for a cross-project link. */
    entity_project_id?: string;
    review_status?: string;
    confidence?: number | null;
    projection_run_id?: string | null;
    projector_id?: string | null;
    write_scope?: string | null;
    source_kind?: string | null;
    evidence_count?: number;
    freshness?: OntologyRelationshipFreshness;
    source?: OntologyRelationshipSource;
    lineage?: OntologyRelationshipLineage;
    locators?: OntologyRelationshipLocators;
    evidence?: OntologyRelationshipEvidenceItem[];
    review?: OntologyRelationshipReview;
    valid_from?: string | number | null;
    valid_to?: string | number | null;
  }[];
  facet_map?: EntityFacetMap;
}

export interface EntityFacetMap {
  schema: string;
  root_entity_id: string;
  relationship_type: "specialization_of";
  total_facets: number;
  max_depth: number;
  truncated: boolean;
  groups: EntityFacetGroup[];
}

export interface EntityFacetGroup {
  key: string;
  label: string;
  count: number;
  facets: EntityFacet[];
}

export interface EntityFacet {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  mention_count: number;
  depth: number;
  parent_entity_id: string;
  relationship_id: string;
  relationship_type: "specialization_of";
  group_key: string;
  group_label: string;
}

export interface OntologyRelationshipSource {
  asset_kind: string | null;
  asset_id: string | null;
  materialization_id: string | null;
  locator: Record<string, unknown> | null;
}

export interface OntologyRelationshipLineage {
  projection_run_id: string | null;
  projector_id: string | null;
  write_scope: string | null;
}

export interface OntologyRelationshipLocators {
  source: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  evidence: Array<Record<string, unknown>>;
}

export interface OntologyRelationshipFreshness {
  status: string;
  source_kind: string | null;
  last_updated_at: string | null;
  active_evidence_count: number;
  stale_evidence_count: number;
}

export interface OntologyRelationshipEvidenceItem {
  id: string;
  source: OntologyRelationshipSource;
  evidence_locator: Record<string, unknown> | null;
  evidence_summary: string | null;
  output_locator: Record<string, unknown> | null;
  projector_id: string | null;
  write_scope: string | null;
  confidence: number | null;
  review_status: string;
  status: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface OntologyRelationshipReview {
  status: string | null;
  proposal_count: number;
  statuses: string[];
  proposals?: Array<Record<string, unknown>>;
}

export interface EntityProfile {
  id: string;
  entity_id: string;
  display_name: string;
  summary: string;
  properties: Record<string, unknown>;
  claim_groups: EntityProfileClaimGroup[];
  conflicts: EntityProfileClaimGroup[];
  provenance_summary: {
    property_count?: number;
    claim_group_count?: number;
    conflict_count?: number;
    evidence_count?: number;
  };
  source_counts: Record<string, unknown>;
  freshness: {
    status: string;
    source_fingerprint: string;
    materialized_at: string | null;
    last_source_at: string | null;
  };
  user_edits: {
    fields: string[];
    last_edited_at: string | null;
  };
  generated_fields: Record<string, unknown>;
  projection_run_id: string | null;
}

export interface EntityProfileClaimGroup {
  property_name: string;
  current_value: unknown;
  evidence_count: number;
  source_kinds: string[];
  source_counts: Record<string, number>;
  value_fingerprints: string[];
  /** Distinct values across sources; ``value_fingerprints`` is a preview. */
  value_fingerprint_count?: number;
  has_conflict: boolean;
  statuses: string[];
  latest_recorded_at: string | null;
  confidence: number | null;
}

export interface PropertyProvenanceSummary {
  property_name: string;
  evidence_count: number;
  source_kinds: string[];
  has_conflict: boolean;
  statuses: string[];
  latest_recorded_at: string | null;
}

/** The document passage a value was asserted from. `quote` and
 *  `document_title` are null, and `quote_withheld` true, for a reader who may
 *  not read the document's content. */
export interface PropertyDocumentCitation {
  document_id: string;
  document_title: string | null;
  page_number: number | null;
  chunk_id: string | null;
  quote: string | null;
  quote_withheld: boolean;
  verification: Record<string, unknown> | null;
}

export interface PropertyProvenanceRecord {
  id: string;
  target_kind: string;
  property_name: string;
  value_fingerprint: string;
  value_type: string;
  status: string;
  source: {
    kind: string;
    id: string;
    locator: Record<string, unknown> | null;
    breadcrumb: string | null;
  };
  output: {
    kind: string;
    entity_id: string | null;
    relationship_id: string | null;
    locator: Record<string, unknown> | null;
    breadcrumb: string | null;
  };
  mapping_id: string | null;
  materialization_run_id: string | null;
  source_transaction_id: string | null;
  document_id: string | null;
  document_chunk_id: string | null;
  source_columns: string[];
  identity_values: Record<string, unknown>;
  emitter: Record<string, unknown>;
  confidence: number | null;
  review_status?: string;
  /** Set when the value was asserted from a verified document quote. */
  citation?: PropertyDocumentCitation | null;
  created_at: string;
}

export interface PropertyProvenanceResponse {
  property_name: string;
  summary?: PropertyProvenanceSummary;
  records: PropertyProvenanceRecord[];
  pagination: {
    limit: number;
    total?: number;
    has_more: boolean;
    next_cursor: string | null;
  };
}

/** One entity's brief: what it touches, what is active around it, and a
 *  named-parts score. Mirrors ``GET /network/entity/{id}/brief``; see
 *  docs/api/entity-brief.md. */
export interface EntityBrief {
  id: string;
  entity_type: string;
  canonical_name: string;
  as_of: string;
  completed_refresh?: boolean;
  score: {
    value: number;
    band: "low" | "elevated" | "high" | "severe";
    components: Array<{
      key: string;
      value: number;
      weight: number;
      contribution: number;
      property?: string;
      source?: string;
      readings?: number;
    }>;
  } | null;
  learned_scores: Array<{ property: string; value: number }>;
  relationships: Array<{
    relationship_type: string;
    direction: "outgoing" | "incoming" | string;
    total: number;
    entities: Array<{
      id: string;
      name: string;
      entity_type: string;
      /** The numbers the card asked for, by property, when the entity has them. */
      glance?: Record<string, number>;
      /** One hop further out: timed entities active beside this neighbour, and
       *  coverage naming it in the signal window. Counts, never names. */
      active_count?: number;
      mention_count?: number;
    }>;
  }>;
  relationships_total: number;
  activity: {
    active: Array<{
      id: string;
      name: string;
      entity_type: string;
      relationship_type: string;
      direction: string;
      starts: string | null;
      ends: string | null;
    }>;
    recent_count: number;
  };
  /** What is active within reach of the entity's own position, edge or no
   *  edge. Absent from the scorer's read; ``available`` is false where the
   *  database cannot measure distance. */
  nearby?: {
    radius_km: number;
    available: boolean;
    active: Array<{ id: string; name: string; entity_type: string; km: number; ends: string | null }>;
    total: number;
  };
  signals: Array<{
    id: string;
    name: string;
    entity_type: string;
    at: string;
    matched: string;
  }>;
  /** How many signals fell in the window; ``signals`` is the first few. */
  signal_total?: number;
  /** ``text_mention`` when the project's mention edges answered, ``name_scan``
   *  when the brief searched names itself. */
  signal_source?: "text_mention" | "name_scan";
  signal_days: number;
  timed_types: string[];
  /** The recorded ``brief_score`` timeline, one point per day, and the change
   *  across it; empty until the scheduled scorer has run. */
  trend?: {
    property: string;
    days: number;
    points: Array<{ at: string; value: number }>;
    delta: number | null;
  };
}
