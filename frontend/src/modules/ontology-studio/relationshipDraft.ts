import { defineSourceText } from "@/lib/i18n";
import {
  cleanProperties,
  normalizeProperties,
  type OntologyProperty,
  type RelationshipTypeDetail,
} from "./schemaApi";

// ---------------------------------------------------------------------------
// Relationship editor state

export interface RelationshipDraft {
  name: string;
  display_name: string;
  description: string;
  from_entity_type: string;
  to_entity_type: string;
  /** Project that owns the source kind; null is this project. Set only on create. */
  from_type_project_id: string | null;
  /** Project that owns the target kind; null is this project. Set only on create. */
  to_type_project_id: string | null;
  cardinality: string;
  predicate_aliases: string[];
  properties: OntologyProperty[];
  inference_enabled: boolean;
  inference_policy: string;
}

export function draftFromRelationship(
  rel: RelationshipTypeDetail,
): RelationshipDraft {
  return {
    name: rel.name,
    display_name: rel.display_name,
    description: rel.description ?? "",
    from_entity_type: rel.from_entity_type,
    to_entity_type: rel.to_entity_type,
    from_type_project_id: rel.from_type_project_id ?? null,
    to_type_project_id: rel.to_type_project_id ?? null,
    cardinality: rel.cardinality,
    predicate_aliases: rel.predicate_aliases ?? [],
    properties: normalizeProperties(rel.properties),
    inference_enabled: rel.inference_enabled,
    inference_policy: rel.inference_policy
      ? JSON.stringify(rel.inference_policy, null, 2)
      : "",
  };
}

export const EMPTY_RELATIONSHIP_DRAFT: RelationshipDraft = {
  name: "",
  display_name: "",
  description: "",
  from_entity_type: "*",
  to_entity_type: "*",
  from_type_project_id: null,
  to_type_project_id: null,
  cardinality: "many_to_many",
  predicate_aliases: [],
  properties: [],
  inference_enabled: false,
  inference_policy: "",
};

/** A side in another project names one kind of that project, never "any". */
export function relationshipSidesReady(draft: RelationshipDraft): boolean {
  return (
    (draft.from_type_project_id === null ||
      (draft.from_entity_type !== "*" && draft.from_entity_type.trim() !== "")) &&
    (draft.to_type_project_id === null ||
      (draft.to_entity_type !== "*" && draft.to_entity_type.trim() !== ""))
  );
}

/** The PATCH body. Side projects are fixed once the link kind exists. */
export function relationshipWritePayload(draft: RelationshipDraft) {
  let policy: Record<string, unknown> = {};
  if (draft.inference_policy.trim()) {
    const parsed: unknown = JSON.parse(draft.inference_policy);
    if (
      typeof parsed !== "object" ||
      parsed === null ||
      Array.isArray(parsed)
    ) {
      throw new Error(
        defineSourceText("Inference policy must be a JSON object"),
      );
    }
    policy = parsed as Record<string, unknown>;
  }
  return {
    display_name: draft.display_name.trim(),
    description: draft.description.trim() || null,
    from_entity_type: draft.from_entity_type.trim() || "*",
    to_entity_type: draft.to_entity_type.trim() || "*",
    cardinality: draft.cardinality,
    predicate_aliases: draft.predicate_aliases,
    properties: cleanProperties(draft.properties),
    inference_enabled: draft.inference_enabled,
    inference_policy: policy,
  };
}

/** The POST body: the PATCH body plus the project of each side. */
export function relationshipCreatePayload(draft: RelationshipDraft) {
  return {
    name: draft.name.trim(),
    ...relationshipWritePayload(draft),
    from_type_project_id: draft.from_type_project_id,
    to_type_project_id: draft.to_type_project_id,
  };
}

/** "team", or "team in Athletics" when the kind belongs to another project. */
export function linkSideText(
  typeName: string,
  projectId: string | null | undefined,
  projectNames: Map<string, string>,
): string {
  if (!projectId) return typeName;
  return defineSourceText("{kind} in {project}", {
    kind: typeName,
    project:
      projectNames.get(projectId) ?? defineSourceText("another project"),
  });
}
