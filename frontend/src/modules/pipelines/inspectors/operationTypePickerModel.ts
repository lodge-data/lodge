import type { EntityTypeOption, OntologyVocabulary } from "./ontologyVocabulary";

export function operationTypeGroupsForPicker(
  vocabulary: OntologyVocabulary | null,
): EntityTypeOption[] {
  return (vocabulary?.entityTypes ?? []).filter(
    (type) => type.operational && type.operations.length > 0,
  );
}
