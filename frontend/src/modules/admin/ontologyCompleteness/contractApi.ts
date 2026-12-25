import {
  createRelationshipType,
  listRelationshipTypes,
  updateRelationshipType,
} from "@/modules/pipelines/api";
import { defineSourceText, defineText, sourceText } from "@/lib/i18n";

export async function ensureGlobalRelationshipProjector(projectId: string) {
  const relationships = await listRelationshipTypes({ projectId });
  const active = relationships.filter(
    (relationship) => !relationship.deprecated_at,
  );
  const enabledWildcard = active.find(
    (relationship) =>
      relationship.inference_enabled &&
      (relationship.from_entity_type === "*" ||
        relationship.to_entity_type === "*"),
  );
  if (enabledWildcard) return;
  const candidate =
    active.find((relationship) => relationship.name === "related_to") ??
    active.find(
      (relationship) =>
        relationship.from_entity_type === "*" ||
        relationship.to_entity_type === "*",
    );
  if (candidate) {
    await updateRelationshipType(candidate.id, projectId, {
      inference_enabled: true,
      inference_policy: {
        ...(candidate.inference_policy ?? {}),
        confidence_threshold:
          candidate.inference_policy?.confidence_threshold ?? 0.72,
        auto_accept: candidate.inference_policy?.auto_accept ?? false,
      },
    });
    return;
  }
  try {
    await createRelationshipType({
      project_id: projectId,
      name: "related_to",
      display_name: defineSourceText("Related to"),
      description: sourceText(
        defineText("Default project inferred relationship type."),
      ),
      from_entity_type: "*",
      to_entity_type: "*",
      cardinality: "many_to_many",
      inference_enabled: true,
      inference_policy: {
        confidence_threshold: 0.72,
        auto_accept: false,
      },
    });
  } catch (err) {
    const refreshed = await listRelationshipTypes({ projectId });
    const duplicate = refreshed.find(
      (relationship) => relationship.name === "related_to",
    );
    if (!duplicate) throw err;
    await updateRelationshipType(duplicate.id, projectId, {
      inference_enabled: true,
      inference_policy: {
        ...(duplicate.inference_policy ?? {}),
        confidence_threshold:
          duplicate.inference_policy?.confidence_threshold ?? 0.72,
        auto_accept: duplicate.inference_policy?.auto_accept ?? false,
      },
    });
  }
}
