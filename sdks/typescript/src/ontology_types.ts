export type QueryValue = string | number | boolean | string[] | undefined;
export type Query = Record<string, QueryValue>;

export interface OntologyTransport {
  get(path: string, query: Query): Promise<unknown>;
  /** `ownRetry`: the caller waits out a 429/503 itself. `read`: the POST
   *  only reads, so a 503 may be retried like a GET's (see RequestOptions). */
  post(
    path: string,
    query: Query,
    body: unknown,
    options?: { ownRetry?: true; read?: true },
  ): Promise<unknown>;
}

export type EntityRecord = {
  resolved_records?: {
    id: string;
    project_id: string;
    canonical_name: string | null;
    entity_type: string;
    properties: Record<string, unknown>;
  }[] | null;
  id: string;
  entity_type?: string | null;
  canonical_name?: string | null;
  mention_count?: number;
  avatar_url?: string | null;
  properties?: Record<string, unknown>;
  /** Requested temporal values; never merged into static properties. */
  timeseries_snapshot?: { as_of: string; values: SnapshotValue[] };
  /** Optional canonical relationship summaries, with explicit overflow metadata. */
  relationships?: RelationshipRecord[];
  relationships_window?: {
    limit: number;
    returned: number;
    has_more: boolean;
    total: number;
  };
  [key: string]: unknown;
};
export type RelationshipRecord = {
  id: string;
  from_entity_id: string;
  to_entity_id: string;
  relationship_type: string | null;
  properties?: Record<string, unknown> | null;
  [key: string]: unknown;
};
export type SnapshotValue = {
  property_name: string;
  value_type: string;
  value: unknown;
  observed_at: string | null;
  first_observed_at: string | null;
  last_observed_at: string | null;
  has_open_ended_interval: boolean;
  source_count: number;
};
export type Page<T> = {
  items: T[];
  limit: number;
  offset: number;
  hasMore: boolean;
  nextOffset: number | null;
};
export type EntityPage = Page<EntityRecord> & {
  /** Pass back as `cursor` to continue; null on the last page. */
  nextCursor: string | null;
  /** Only when `includeTotal` was requested. */
  total: number | null;
  requestedLimit: number;
  effectiveLimit: number;
};
export type EntityRelationshipPage = Page<RelationshipRecord> & {
  total: number;
  validAt: string | null;
  validFrom: string | null;
  validTo: string | null;
};
export type EntityRelationshipsBatch = {
  validAt: string | null;
  validFrom: string | null;
  validTo: string | null;
  items: {
    entityId: string;
    items: RelationshipRecord[];
    total: number;
    hasMore: boolean;
  }[];
};
export type TraversedRelationship = RelationshipRecord & {
  /** The hop that found it: 1 for a relationship of a start entity. */
  depth: number;
};
export type RelationshipTraversal = {
  /** The requested start entities the caller may read, in request order. */
  startEntityIds: string[];
  /** Each relationship once, in the order the walk found it. */
  edges: TraversedRelationship[];
  /** Every entity reached, start entities first; empty without `includeEntities`. */
  entities: {
    id: string;
    entityType: string | null;
    canonicalName: string | null;
    depth: number;
  }[];
  /** Deepest hop that returned an edge; 0 when none. */
  depthReached: number;
  truncated: boolean;
  /** `max_edges`: the edge cap cut the walk short. `max_depth`: edges remain beyond the last hop. */
  truncatedReason: "max_edges" | "max_depth" | null;
};
export type EntitySnapshotBatch = {
  asOf: string;
  historiesComplete?: boolean;
  summariesComplete?: boolean;
  items: {
    entityId: string;
    entity?: EntityRecord;
    values: SnapshotValue[];
    histories?: Record<string, unknown>;
    summaries?: TimeSeriesSummary[];
  }[];
};

export type EntitySummaryCohort = EntitySnapshotBatch & {
  hasMore: boolean;
  nextCursor: string | null;
  requestedLimit: number;
  effectiveLimit: number;
  summaryIndex?: SummaryProjectionIndex;
  /** Present when `historySummary.projection.transitions` was requested. */
  summaryTransitions?: SummaryTransitions;
  /**
   * Which projection revision answered. A caller paging a projection read checks
   * that every page names the same revision.
   */
  summaryProjection?: { status: string; fresh: boolean; revision: string | null };
};

/** Entity outcomes between two consecutive requested windows. */
export type SummaryTransitionPair = {
  from: string;
  to: string;
  moved: number;
  stayed: number;
  /** In both windows, but the bounds do not order the two memberships. */
  unsequenced: number;
  departed: number;
  arrived: number;
};

/** `[pairIndex, keys (aligned with countBy), present, moved, stayed, departed, unsequenced]`. */
export type SummaryTransitionCount = [number, unknown[], number, number, number, number, number];

/** `[windowIndex, keys (aligned with countBy), memberships, entities]`. */
export type SummaryTransitionMembershipCount = [number, unknown[], number, number];

/**
 * `[entityId, name, fromWindow, toWindow, outcome, fromGroup, toGroup, fromValues,
 * toValues, priorValues]`. Windows index `windows`; value lists align with `values`;
 * `priorValues` is the last membership in the window before `fromWindow`, or null.
 */
export type SummaryTransitionRow = [
  string,
  string,
  number,
  number,
  "moved" | "stayed" | "unsequenced",
  unknown,
  unknown,
  unknown[],
  unknown[],
  unknown[] | null,
];

export type SummaryTransitions = {
  dimension: string;
  windows: string[];
  values: string[];
  pairs: SummaryTransitionPair[];
  within: Array<{ window: string; moved: number }>;
  countBy: string[];
  countColumns: string[];
  counts: SummaryTransitionCount[];
  membershipCounts: SummaryTransitionMembershipCount[];
  rowColumns: string[];
  rows: SummaryTransitionRow[];
  /** Rows across every page; follow `nextCursor` while `hasMore`. */
  rowCount: number;
  hasMore: boolean;
  nextCursor: string | null;
};

export type SummaryTransitionBin = {
  key: string;
  gt?: number;
  gte?: number;
  lt?: number;
  lte?: number;
};

/** See docs/api/entity-timeseries.md, "Transitions". */
export type SummaryTransitionsRequest = {
  /** A groupBy property; an entity moved when its value differs between windows. */
  dimension: string;
  /** Properties that bound each membership; order and sequencing use them. */
  sequence?: { start: string; end: string };
  /** Per-window values carried on each row, by property name. */
  values?: string[];
  /** Order memberships in a window by start (default) or by end. */
  orderBy?: "start" | "end";
  countBy?: Array<{ field: string; bins?: SummaryTransitionBin[]; change?: boolean }>;
  rows?: "none" | "moves" | "all";
  limit?: number;
  cursor?: string;
};

export type SummaryProjectionMeasure =
  | "entity_count"
  | "window_entity_count"
  | "group_count"
  | "observation_count"
  | "group_change_count";

export type SummaryProjectionIndex = {
  measures: Partial<Record<SummaryProjectionMeasure, number>>;
  windows: Array<{
    key: string;
    entity_count: number;
    group_count: number;
    observation_count: number;
  }>;
  available_windows: string[];
};

export type TimeSeriesSummary = {
  /** Requested summary window key when one request contains multiple windows. */
  window?: string;
  group: Record<string, unknown>;
  observation_count: number;
  timestamps: string[];
  values: Record<
    string,
    {
      count?: number;
      numeric_count?: number;
      sum?: number | null;
      mean?: number | null;
      min?: number | null;
      max?: number | null;
      first?: unknown;
      last?: unknown;
      source_ref_ids?: string[];
    }
  >;
};

export type EntityView = "full" | "summary";
export type Granularity = "raw" | "minute" | "hour" | "day" | "month" | "year";

export interface ListEntitiesOptions {
  entityType?: string;
  /** Case-insensitive name search before pagination. */
  search?: string;
  /** Require a readable relationship of this type. */
  relationshipType?: string;
  /** Outgoing lists sources; incoming lists targets. Defaults to outgoing. */
  relationshipDirection?: "outgoing" | "incoming";
  /** Type and property filters on the opposite endpoint. */
  relatedEntityType?: string;
  /** Explicit opposite-endpoint cohort. Empty means no matches, not all entities. */
  relatedEntityIds?: string[];
  relatedProp?: string[];
  /** Relationship validity filter, applied before cohort pagination. Zoned ISO dates. */
  validAt?: string;
  validFrom?: string;
  validTo?: string;
  /** `key:op[:value]` filters, at most 32. */
  prop?: string[];
  /** `key` or `key:asc|desc`; a property name or mention_count, name, updated_at, created_at. */
  orderBy?: string;
  /** Property names to return; enables cell-budgeted pages up to 10,000 rows. */
  fields?: string[];
  /** Read temporal values at this time alongside each projected entity. */
  snapshotAsOf?: string;
  /** Temporal fields to read; defaults to `fields` for backward compatibility. */
  snapshotFields?: string[];
  /** Include up to 10 visible relationship summaries per entity; 0 omits them. */
  relationshipLimit?: number;
  /** Up to 10,000. Without `fields` or the summary view, whole records arrive in several requests, so name the fields you need. */
  limit?: number;
  cursor?: string;
  offset?: number;
  includeAll?: boolean;
  includeTotal?: boolean;
  view?: EntityView;
}
export interface CountEntitiesOptions {
  entityType?: string;
  prop?: string[];
  includeAll?: boolean;
}
export interface GetEntitiesOptions {
  fields?: string[];
  view?: EntityView;
  includeAll?: boolean;
}
/**
 * What one requested entity id resolved to. `redirect`: the id was merged
 * away and `entityId` is the survivor, whose record is in `items`.
 * `tombstone`: deleted, with `reason`, `successorId` (when readable) and
 * `deletedAt`. `not_found`: nothing readable answers to the id; a missing id
 * and a hidden one look the same.
 */
export type EntityRef = {
  requestedId: string;
  status: "live" | "redirect" | "tombstone" | "not_found";
  entityId: string | null;
  reason: string | null;
  successorId: string | null;
  deletedAt: string | null;
};
export type ResolvedEntities = {
  items: EntityRecord[];
  /** One entry per requested id, in request order, without duplicates. */
  refs: EntityRef[];
};
export interface ResolveIdentifiersOptions {
  /** Only report entities of this type. Omit to match any type. */
  entityType?: string;
}
export type IdentifierMatch = {
  /** The visible entity that answers to the value. */
  entityId: string;
  entityType: string;
  canonicalName: string | null;
  /**
   * `direct`: the entity carries the identifier itself. `merged_member`: only
   * an entity merged into it carried the identifier.
   */
  matchedVia: "direct" | "merged_member";
  /** Entities merged into this one that carry the identifier. */
  mergedMemberIds: string[];
};
export type IdentifierResolutionItem = {
  /** The value exactly as submitted, as a string. */
  value: string;
  /** The stored form it was looked up as; null when the namespace rejects it. */
  normalizedValue: string | null;
  /** `ambiguous` means several entities answer to the value; all are in `matches`. */
  status: "resolved" | "ambiguous" | "unresolved";
  reason: "no_live_match" | "invalid_value" | null;
  matches: IdentifierMatch[];
};
export type IdentifierResolution = {
  namespace: string;
  entityType: string | null;
  /** One item per submitted value, in request order. */
  items: IdentifierResolutionItem[];
};
export interface SearchEntitiesOptions {
  query: string;
  entityTypes?: string[];
  limit?: number;
  offset?: number;
  includeAll?: boolean;
}
export interface ListRelationshipsOptions {
  relationshipType?: string;
  limit?: number;
  offset?: number;
}
export interface EntityRelationshipsOptions {
  relationshipType?: string;
  validAt?: string;
  validFrom?: string;
  validTo?: string;
  limit?: number;
  offset?: number;
}
export interface EntitiesRelationshipsOptions {
  /** Summary omits properties/evidence; relationship IDs retain access to full detail. */
  view?: "full" | "summary";
  relationshipType?: string;
  validAt?: string;
  validFrom?: string;
  validTo?: string;
  limitPerEntity?: number;
}
export interface TraverseRelationshipsOptions {
  /** Allowlist: only relationships of these types are walked and returned. */
  relationshipTypes: string[];
  /** `out` follows source to target, `in` target to source, `both` either. Default `out`. */
  direction?: "out" | "in" | "both";
  /** Hops from the start entities, 1..8. Default 3. */
  maxDepth?: number;
  /** Most edges returned, 1..5000. Reaching it sets `truncated`. Default 1000. */
  maxEdges?: number;
  /** When set, every entity on the walk (start entities included) must be of one of these types. */
  entityTypes?: string[];
  /** Return the id, type and name of every entity reached. Default true. */
  includeEntities?: boolean;
  /** Summary omits edge properties and evidence. Default `summary`. */
  view?: "full" | "summary";
  validAt?: string;
  validFrom?: string;
  validTo?: string;
}
export type * from "./ontology_citation_types.js";

export interface GetEntityOptions {
  resolvedProjectId?: string;
  relationshipLimit?: number;
  facetDepth?: number;
  facetLimit?: number;
}
export interface EntityFacetsOptions {
  includeAll?: boolean;
  topValuesLimit?: number;
  /** false skips observed-value aggregates but still returns property filter schema. */
  includePropertyStats?: boolean;
  /** false skips all property metadata; returns type counts and latest_at only. */
  includeProperties?: boolean;
}
export interface PropertyValuesOptions {
  key: string;
  query?: string;
  limit?: number;
  offset?: number;
}
export interface TimeSeriesOptions {
  start: string;
  end: string;
  granularity?: Granularity;
  limit?: number;
}
export interface SnapshotOptions {
  asOf: string;
}
export interface SnapshotBatchOptions {
  asOf: string;
  /** Omit scalar snapshot values when only a bounded history summary is needed. */
  includeSnapshot?: boolean;
  /** Complete histories for the selected properties, or an explicit capacity error. */
  includeHistory?: boolean;
  /** Complete summaries over an explicit window, grouped by aligned property values. */
  historySummary?: {
    start: string;
    end: string;
    anchorProperty: string;
    groupBy?: string[];
    /** Return every timestamp (default), only first/last bounds, or none. */
    timestampMode?: "all" | "bounds" | "none";
    /** Include source reference ids in each property aggregate. Defaults to true. */
    includeSourceRefs?: boolean;
    /** Compact removes repeated wire keys and collapses single-observation cells; the SDK restores the ordinary result shape. */
    wireFormat?: "objects" | "compact";
    /** Return only the aggregate fields the caller consumes. All fields are returned by default. */
    valueFields?: Array<
      | "count"
      | "numeric_count"
      | "sum"
      | "mean"
      | "min"
      | "max"
      | "first"
      | "last"
      | "source_ref_ids"
    >;
    /** Named bounded windows summarized in one scan of the selected cohort. */
    windows?: Array<{ key: string; start: string; end: string }>;
    /** Return compact declarative aggregates instead of entity rows. */
    projection?: {
      measures?: SummaryProjectionMeasure[];
      /** Entities whose group along one dimension changed between consecutive windows. */
      transitions?: SummaryTransitionsRequest;
    };
  };
  propertyNames?: string[];
}
export interface SummaryCohortOptions {
  entityType: string;
  /** Static entity-property filters using the same syntax as listEntities. */
  prop?: string[];
  /** Keep only summary groups whose named value is in the supplied list. */
  groupFilters?: Record<string, string[]>;
  /** Static entity properties to return beside each summary. */
  fields?: string[];
  /** Use summary when only entity identity is needed beside time-series data. */
  view?: "full" | "summary";
  propertyNames: string[];
  historySummary: NonNullable<SnapshotBatchOptions["historySummary"]>;
  limit?: number;
  cursor?: string;
}
