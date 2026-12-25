export const ENTITY_INFO_RELATIONSHIP_LIMIT = 40;
export const ENTITY_INFO_FACET_LIMIT = 80;
export const ENTITY_PANEL_RELATIONSHIP_LIMIT = 32;
export const ENTITY_PREVIEW_RELATIONSHIP_LIMIT = 1;
export const ENTITY_SUMMARY_RELATIONSHIP_LIMIT = 4;

export function ontologyEntityDetailPath(
  entityId: string,
  {
    relationshipLimit,
    facetLimit,
  }: {
    relationshipLimit: number;
    facetLimit?: number;
  },
): string {
  const params = new URLSearchParams({
    relationship_limit: String(relationshipLimit),
  });
  if (facetLimit !== undefined) {
    params.set("facet_limit", String(facetLimit));
  }
  return `/ontology/entities/${encodeURIComponent(entityId)}?${params.toString()}`;
}

export function networkEntityDetailPath(
  entityId: string,
  projectId: string,
  {
    relationshipLimit,
    includeRelationships = true,
    includeMetrics = true,
  }: {
    relationshipLimit: number;
    /** False leaves out the relationship window, which ranks and counts
     *  every edge of the entity: a hub's slowest part of the read. */
    includeRelationships?: boolean;
    /** False leaves out the per-caller degree figures, which read every
     *  incident edge's policy and markings. */
    includeMetrics?: boolean;
  },
): string {
  const params = new URLSearchParams({
    project_id: projectId,
    relationship_limit: String(relationshipLimit),
  });
  if (!includeRelationships) params.set("include_relationships", "false");
  if (!includeMetrics) params.set("include_metrics", "false");
  return `/network/entity/${encodeURIComponent(entityId)}?${params.toString()}`;
}

/** The brief: what the entity touches, what is active around it, a score. */
export function networkEntityBriefPath(
  entityId: string,
  projectId: string,
  {
    scoreProperty,
    signalDays,
    glanceProperties,
  }: { scoreProperty?: string; signalDays?: number; glanceProperties?: string[] },
): string {
  const params = new URLSearchParams({ project_id: projectId });
  if (scoreProperty) params.set("score_property", scoreProperty);
  if (signalDays) params.set("signal_days", String(signalDays));
  if (glanceProperties && glanceProperties.length > 0) {
    params.set("glance_properties", glanceProperties.join(","));
  }
  return `/network/entity/${encodeURIComponent(entityId)}/brief?${params.toString()}`;
}

/** The entity's own page in the app shell, for a link that leaves the pane. */
export function entityPagePath(projectId: string, entityId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/entities/${encodeURIComponent(entityId)}`;
}

/** Relationships past the detail response's first page. The detail read
 *  carries enough to fill the tab; the rest are fetched a page at a time. */
export const ENTITY_RELATIONSHIP_PAGE_SIZE = 100;

export function entityRelationshipsPath(
  entityId: string,
  projectId: string | undefined,
  { limit, offset }: { limit: number; offset: number },
): string {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (projectId) params.set("project_id", projectId);
  return `/ontology/entities/${encodeURIComponent(entityId)}/relationships?${params.toString()}`;
}
