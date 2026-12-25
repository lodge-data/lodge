import { useOntologyVocabulary } from "./ontologyVocabulary";
import { LinkedToBuilderFields } from "./LinkedToBuilder";
import { ObjectStatePicker } from "./ObjectStatePicker";

/**
 * Guided controls for ontology-aware node config fields, resolved from the
 * schema's `x-lodge-picker` annotation. Every option list is live project
 * vocabulary (entity types, relationship types, typed property definitions),
 * so operators pick from what actually exists instead of typing wire strings.
 */

export type {
  EntityTypeOption,
  OntologyVocabulary,
  PropertyDefinitionOption,
} from "./ontologyVocabulary";
export { EntityTypePicker, EntityTypesMultiPicker } from "./EntityTypePickers";
export { PropertyFiltersBuilder } from "./PropertyFiltersBuilder";
export { OperationTypePicker } from "./OperationTypePicker";
export { ObjectStatePicker } from "./ObjectStatePicker";

export function LinkedToBuilder({
  projectId,
  value,
  onChange,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const vocabulary = useOntologyVocabulary(projectId);
  return (
    <LinkedToBuilderFields
      value={value}
      onChange={onChange}
      vocabulary={vocabulary}
      renderObjectState={({ value: stateValue, onChange: changeState, entityType }) => (
        <ObjectStatePicker
          projectId={projectId}
          value={stateValue}
          onChange={changeState}
          selectedEntityTypes={entityType ? [entityType] : undefined}
        />
      )}
    />
  );
}
