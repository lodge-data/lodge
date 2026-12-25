/**
 * Schema-section API: entity types, relationship types, and property
 * definitions. Payload shapes mirror the admin endpoints exactly (the
 * ontology validators live server-side); only the UI above is new.
 */

import { ApiRequestError, apiFetch } from "@/api/client";

export { PROPERTY_TYPES, GEO_BINDING_KINDS, normalizeTimeBinding, validateTimeBinding, normalizeGeoBinding, validateGeoBinding, geoBindingPayload, normalizeProperties, cleanProperties, isUndatedType, isUndecided, undecidedProperties } from "./propertyDefinitions";
export type { OntologyProperty, GeoBindingKind, GeoBinding, TimeBinding } from "./propertyDefinitions";
import type { OntologyProperty, TimeBinding } from "./propertyDefinitions";

// ---------------------------------------------------------------------------
// Entity types

export interface OperationalState {
  name: string;
  display_name?: string;
  description?: string;
  color?: string;
  icon?: string;
  terminal?: boolean;
}

export interface OperationalConfig {
  enabled?: boolean;
  initial_state?: string | null;
  states?: OperationalState[];
}

export interface EntityTypeDetail {
  id: string;
  name: string;
  display_name: string;
  description: string | null;
  icon: string | null;
  color: string | null;
  stratum: string;
  parent_type: string | null;
  properties: Record<string, unknown>[];
  operational_config: OperationalConfig | null;
  geo_binding: Record<string, unknown>;
  geo_track_binding: Record<string, unknown>;
  time_binding: Record<string, unknown>;
  type_aliases: string[];
  avatar_property?: string | null;
  /** Entity writes refuse properties this type does not declare. */
  deprecated_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EntityTypeWritePayload {
  display_name: string;
  description: string | null;
  icon: string | null;
  color: string | null;
  parent_type: string | null;
  properties: OntologyProperty[];
  operational_config: OperationalConfig;
  /** ``null`` unbinds the type. On PATCH that travels as ``clear_fields``. */
  geo_binding: Record<string, string | number | boolean> | null;
  /** ``{}`` makes the type timeless; on PATCH that is an explicit clear, for
   *  the same reason the geo binding needs one. */
  time_binding: TimeBinding;
  type_aliases: string[];
  avatar_property?: string | null;
  /**
   * Save the binding without placing this type's entities in the same request.
   * Only for a type the server refuses to place inline (413); setting it commits
   * the caller to driving {@link placeEntityTypeGeometry} to completion, because
   * until then the type is bound with entities that are not on the map.
   */
  defer_geo_placement?: boolean;
}

export function listEntityTypes(
  projectId: string,
  signal?: AbortSignal,
  { includeOperations = true }: { includeOperations?: boolean } = {},
): Promise<EntityTypeDetail[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    include_deprecated: "true",
    include_operations: String(includeOperations),
  });
  return apiFetch<EntityTypeDetail[]>(`/admin/entity-types?${params}`, {
    signal,
  });
}

export function createEntityType(
  projectId: string,
  payload: EntityTypeWritePayload & { name: string; stratum: string },
): Promise<EntityTypeDetail> {
  const { geo_binding, ...rest } = payload;
  return apiFetch<EntityTypeDetail>("/admin/entity-types", {
    method: "POST",
    // Create takes a plain object; ``{}`` is the unbound value.
    body: JSON.stringify({
      project_id: projectId,
      ...rest,
      geo_binding: geo_binding ?? {},
    }),
  });
}

export function updateEntityType(
  projectId: string,
  typeId: string,
  payload: EntityTypeWritePayload,
): Promise<EntityTypeDetail> {
  const params = new URLSearchParams({ project_id: projectId });
  const { geo_binding, ...rest } = payload;
  // On PATCH an omitted null means "leave unchanged", so unbinding a type has
  // to be said explicitly through ``clear_fields`` — otherwise clearing the
  // binding in the editor would silently save nothing.
  const { time_binding, avatar_property, ...fields } = rest;
  const clearing = [
    ...(geo_binding === null ? ["geo_binding"] : []),
    ...(Object.keys(time_binding ?? {}).length === 0 ? ["time_binding"] : []),
    ...(avatar_property === null ? ["avatar_property"] : []),
  ];
  const body = {
    ...fields,
    ...(avatar_property ? { avatar_property } : {}),
    ...(geo_binding === null ? {} : { geo_binding }),
    ...(Object.keys(time_binding ?? {}).length === 0 ? {} : { time_binding }),
    ...(clearing.length > 0 ? { clear_fields: clearing } : {}),
  };
  return apiFetch<EntityTypeDetail>(`/admin/entity-types/${typeId}?${params}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** Move a mistaken static coordinate mapping onto valid-time playback. */
export function updateEntityTypeGeoTrackBinding(
  projectId: string,
  typeId: string,
  binding: Record<string, string>,
): Promise<EntityTypeDetail> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<EntityTypeDetail>(`/admin/entity-types/${typeId}?${params}`, {
    method: "PATCH",
    // The static binding stays: it is what places each entity at its latest
    // known location, and the history it now points at is what supplies it.
    body: JSON.stringify({ geo_track_binding: binding }),
  });
}

/** One slice of a resumable placement pass. */
export interface GeoPlacementPage {
  entity_type: string;
  placed: number;
  changed: number;
  next_cursor: string | null;
  done: boolean;
}

export function placeEntityTypeGeometry(
  projectId: string,
  typeId: string,
  cursor?: string | null,
): Promise<GeoPlacementPage> {
  const params = new URLSearchParams({ project_id: projectId });
  if (cursor) params.set("cursor", cursor);
  return apiFetch<GeoPlacementPage>(
    `/admin/entity-types/${typeId}/place-geometry?${params}`,
    { method: "POST" },
  );
}

/**
 * Drive a deferred placement pass to completion, reporting progress.
 *
 * Slice size is the server's, so the number of calls is not ours to choose;
 * what this owns is not stopping early. Returning before ``done`` would leave
 * the map short with no error anywhere, which is the failure the whole
 * placement path is built to avoid.
 */
export async function runGeoPlacement(
  projectId: string,
  typeId: string,
  onProgress?: (placed: number) => void,
): Promise<number> {
  let cursor: string | null = null;
  let placed = 0;
  for (;;) {
    const page: GeoPlacementPage = await placeEntityTypeGeometry(
      projectId,
      typeId,
      cursor,
    );
    placed += page.placed;
    onProgress?.(placed);
    // A page that is not done always carries a cursor; treating a missing one
    // as "keep going" would re-place the first slice forever.
    if (page.done || !page.next_cursor) return placed;
    cursor = page.next_cursor;
  }
}

export function setEntityTypeDeprecation(
  projectId: string,
  typeId: string,
  action: "deprecate" | "undeprecate",
): Promise<void> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<void>(`/admin/entity-types/${typeId}/${action}?${params}`, {
    method: "POST",
  });
}

// ---------------------------------------------------------------------------
// Relationship types

export const CARDINALITIES = [
  "one_to_one",
  "one_to_many",
  "many_to_one",
  "many_to_many",
] as const;

export interface RelationshipTypeDetail {
  id: string;
  name: string;
  display_name: string;
  description: string | null;
  from_entity_type: string;
  to_entity_type: string;
  /** The project that owns the source kind, when it is not this project. */
  from_type_project_id?: string | null;
  /** The project that owns the target kind, when it is not this project. */
  to_type_project_id?: string | null;
  cardinality: string;
  properties: Record<string, unknown>[];
  predicate_aliases: string[] | null;
  inference_enabled: boolean;
  inference_policy: Record<string, unknown> | null;
  deprecated_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface RelationshipTypeWritePayload {
  display_name: string;
  description: string | null;
  from_entity_type: string;
  to_entity_type: string;
  cardinality: string;
  properties: OntologyProperty[];
  predicate_aliases: string[];
  inference_enabled: boolean;
  inference_policy: Record<string, unknown>;
}

export function listRelationshipTypesDetailed(
  projectId: string,
  signal?: AbortSignal,
): Promise<RelationshipTypeDetail[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    include_deprecated: "true",
  });
  return apiFetch<RelationshipTypeDetail[]>(
    `/admin/relationship-types?${params}`,
    {
      signal,
    },
  );
}

export function createRelationshipType(
  projectId: string,
  payload: RelationshipTypeWritePayload & {
    name: string;
    from_type_project_id: string | null;
    to_type_project_id: string | null;
  },
): Promise<RelationshipTypeDetail> {
  return apiFetch<RelationshipTypeDetail>("/admin/relationship-types", {
    method: "POST",
    body: JSON.stringify({ project_id: projectId, ...payload }),
  });
}

export function updateRelationshipType(
  projectId: string,
  typeId: string,
  payload: RelationshipTypeWritePayload,
): Promise<RelationshipTypeDetail> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<RelationshipTypeDetail>(
    `/admin/relationship-types/${typeId}?${params}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function setRelationshipTypeDeprecation(
  projectId: string,
  typeId: string,
  action: "deprecate" | "undeprecate",
): Promise<void> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<void>(
    `/admin/relationship-types/${typeId}/${action}?${params}`,
    {
      method: "POST",
    },
  );
}

// ---------------------------------------------------------------------------
// Property definitions + value merging

export interface PropertyDefinition {
  name: string;
  display_name?: string | null;
  type?: string | null;
  entity_types?: string[] | null;
  value_count?: number | null;
}

export interface PropertyFacetValue {
  value: string;
  count: number;
}

export interface PropertyFacet {
  name: string;
  values: PropertyFacetValue[];
  count?: number;
  pending?: boolean;
}

export interface MergeProposal {
  property_name: string;
  values: PropertyFacetValue[];
  suggested_canonical: string;
  reason: "case_variants" | "punctuation_variants";
}

export interface MergeValuesResponse {
  aliases_learned: number;
  entities_resynced: number;
  relationships_resynced: number;
}

export function mergePropertyValues(
  projectId: string,
  propertyName: string,
  canonicalValue: string,
  values: string[],
): Promise<MergeValuesResponse> {
  return apiFetch<MergeValuesResponse>(
    "/admin/ontology/property-values/merge",
    {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId,
        property_name: propertyName,
        canonical_value: canonicalValue,
        values,
      }),
    },
  );
}

export async function loadMergeProposalCount(
  projectId: string,
  signal?: AbortSignal,
): Promise<number> {
  const params = new URLSearchParams({ project_id: projectId });
  const proposals = await apiFetch<MergeProposal[]>(
    `/admin/ontology/property-values/merge-proposals?${params}`,
    { signal },
  );
  return proposals?.length ?? 0;
}

export function listPropertyDefinitions(
  projectId: string,
  signal?: AbortSignal,
): Promise<PropertyDefinition[]> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<PropertyDefinition[]>(
    `/admin/ontology/property-definitions?${params}`,
    { signal },
  );
}

/** How long to wait before asking again while proposals are computed (the API's Retry-After). */
export const MERGE_PROPOSALS_RETRY_MS = 15_000;

export async function loadMergeProposals(
  projectId: string,
  signal?: AbortSignal,
): Promise<{ proposals: MergeProposal[]; pending: boolean }> {
  const params = new URLSearchParams({ project_id: projectId });
  try {
    const proposals = await apiFetch<MergeProposal[]>(
      `/admin/ontology/property-values/merge-proposals?${params}`,
      { signal },
    );
    return { proposals: proposals ?? [], pending: false };
  } catch (err) {
    // A large project's proposals are computed in the background; the API
    // answers 503 until they are ready.
    if (err instanceof ApiRequestError && err.status === 503) {
      return { proposals: [], pending: true };
    }
    throw err;
  }
}

export async function loadPropertyFacetsAndProposals(
  projectId: string,
  signal?: AbortSignal,
): Promise<{
  facets: PropertyFacet[];
  proposals: MergeProposal[];
  proposalsPending: boolean;
}> {
  const params = new URLSearchParams({ project_id: projectId });
  const [facetsResponse, proposals] = await Promise.all([
    apiFetch<{
      filterable_properties: {
        key: string;
        top_values?: PropertyFacetValue[];
        count?: number;
        pending?: boolean;
      }[];
    }>(
      `/ontology/entities/facets?${params}`,
      { signal },
    ),
    loadMergeProposals(projectId, signal),
  ]);
  return {
    facets: (facetsResponse?.filterable_properties ?? []).map((facet) => ({
      name: facet.key,
      values: facet.top_values ?? [],
      count: facet.count,
      pending: facet.pending,
    })),
    proposals: proposals.proposals,
    proposalsPending: proposals.pending,
  };
}
