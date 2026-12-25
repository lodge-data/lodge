import {
  jsonFallback,
  pushShortId,
  pushStringPart,
} from "./assetLocatorFormatHelpers";

/**
 * Ontology Studio locators, including the Operations grammar it absorbed.
 *
 * `object_type` is the retired workspace's spelling of `entity_type` and
 * `action` is its surface for an action type. Both are still accepted rather
 * than rewritten: a stored locator is a historical record of where a write
 * landed, not a pointer to be migrated.
 */
export type OntologyLocator = {
  surface?:
    | "vocabulary"
    | "validation"
    | "runs"
    | "settings"
    | "tabular"
    | "action"
    | "model"
    | "object";
  entity_type?: string;
  object_type?: string;
  relationship_type?: string;
  action_type?: string;
  operation_type_id?: string;
  extraction_batch_id?: string;
  resolution_run_id?: string;
  profile_id?: string;
  mapping_id?: string;
  materialization_run_id?: string;
  settings_path?: string;
};

export function formatOntologyLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Ontology"];
  pushStringPart(parts, locator.surface);
  pushStringPart(parts, locator.entity_type, "entity type");
  pushStringPart(parts, locator.object_type, "object");
  pushStringPart(parts, locator.relationship_type, "relationship");
  pushStringPart(parts, locator.action_type, "action");
  pushShortId(parts, "operation", locator.operation_type_id);
  pushShortId(parts, "batch", locator.extraction_batch_id);
  pushShortId(parts, "run", locator.resolution_run_id);
  pushShortId(parts, "profile", locator.profile_id);
  pushShortId(parts, "mapping", locator.mapping_id);
  pushShortId(parts, "materialization", locator.materialization_run_id);
  pushStringPart(parts, locator.settings_path, "settings");
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}
