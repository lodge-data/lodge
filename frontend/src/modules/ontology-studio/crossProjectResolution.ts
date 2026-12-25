import type { OrganizationProject } from "@/hooks/useOrganizationProjects";
import type { EntityResolutionDecision } from "@/modules/admin/entityResolutionTypes";
import type { RelationshipTypeDetail } from "./schemaApi";

/** ``source_kind`` of decisions a cross-project resolution run writes. */
export const CROSS_PROJECT_SOURCE_KIND = "cross_project_link";

/** What accepting a cross-project decision returns: a link, never a merge. */
export interface LinkedResolutionReview {
  type: "link_result";
  decision: EntityResolutionDecision;
  relationship_id: string;
  from_entity_id: string;
  to_entity_id: string;
  relationship_type: string;
}

/** The run request that matches this project's records to another project's. */
export interface CrossProjectRunTarget {
  targetProjectId: string;
  linkRelationshipType: string;
}

/** The other project of a cross-project decision, or ``null`` for an ordinary one. */
export function crossProjectTargetId(
  decision: Pick<EntityResolutionDecision, "source_kind" | "prediction_metadata">,
): string | null {
  if (decision.source_kind !== CROSS_PROJECT_SOURCE_KIND) return null;
  const value = decision.prediction_metadata?.target_project_id;
  return typeof value === "string" && value ? value : null;
}

/**
 * How a reviewed cross-project pair ended. Accepting one records a link and
 * closes the merge proposal as ``rejected`` with ``same_entity``; rejecting it
 * leaves ``distinct``. ``null`` for an ordinary or still-open decision.
 */
export function crossProjectOutcome(
  decision: Pick<
    EntityResolutionDecision,
    "source_kind" | "prediction_metadata" | "status" | "resolved_outcome"
  >,
): "linked" | "not_the_same" | null {
  if (!crossProjectTargetId(decision) || decision.status !== "rejected") return null;
  return decision.resolved_outcome === "same_entity" ? "linked" : "not_the_same";
}

export function isLinkResult(value: unknown): value is LinkedResolutionReview {
  return (
    Boolean(value) &&
    typeof value === "object" &&
    (value as { type?: unknown }).type === "link_result"
  );
}

/**
 * The link kinds of ``projectId`` a run for ``entityTypeName`` may record
 * matches into ``targetProjectId`` with: active, owned by this project on the
 * source side, from the run's type, and pointing into the target project.
 */
export function crossProjectLinkKinds(
  types: RelationshipTypeDetail[],
  entityTypeName: string,
  targetProjectId: string,
): RelationshipTypeDetail[] {
  return types.filter(
    (type) =>
      !type.deprecated_at &&
      !type.from_type_project_id &&
      type.to_type_project_id === targetProjectId &&
      type.from_entity_type === entityTypeName,
  );
}

/** Name of ``projectId`` from ``projects``; ``null`` when the reader cannot see it. */
export function projectName(
  projects: OrganizationProject[],
  projectId: string | null,
): string | null {
  if (!projectId) return null;
  return projects.find((project) => project.id === projectId)?.name ?? null;
}

/**
 * The run's scope as the reviewer chose it; ``other`` matches another project.
 * The names are what the reviewer saw when choosing, for the summary.
 */
export interface ResolutionRunScopeChoice {
  other: boolean;
  targetProjectId: string;
  targetProjectName: string;
  linkRelationshipType: string;
  linkLabel: string;
}

export const PROJECT_SCOPE: ResolutionRunScopeChoice = {
  other: false,
  targetProjectId: "",
  targetProjectName: "",
  linkRelationshipType: "",
  linkLabel: "",
};

/** The cross-project request a complete choice sends; ``null`` for this project only. */
export function crossProjectRequest(
  scope: ResolutionRunScopeChoice,
): CrossProjectRunTarget | null {
  if (!scope.other || !scope.targetProjectId || !scope.linkRelationshipType) {
    return null;
  }
  return {
    targetProjectId: scope.targetProjectId,
    linkRelationshipType: scope.linkRelationshipType,
  };
}

/** A choice the run can start with: this project, or a target and a link kind. */
export function scopeComplete(scope: ResolutionRunScopeChoice): boolean {
  return !scope.other || crossProjectRequest(scope) !== null;
}
