import type { ConnectorFieldSchema } from "@/api/types";

import { AgentTaskPicker } from "./AgentTaskPicker";
import { FunctionPicker } from "./FunctionPicker";
import {
  ComputeProfilePicker,
  DataTablePicker,
  ModelPicker,
  ModelVersionPicker,
} from "./ModelTrainingPickers";
import { NotificationConnectionPicker } from "./NotificationConnectionPicker";
import {
  EntityTypePicker,
  EntityTypesMultiPicker,
  LinkedToBuilder,
  ObjectStatePicker,
  OperationTypePicker,
  PropertyFiltersBuilder,
} from "./OntologyConfigPickers";
import { NamedValuesEditor } from "./NamedValuesEditor";
import {
  AlertChannelPicker,
  ApprovedModelVersionPicker,
  DataTablesPicker,
  MappingTemplatePicker,
  QualityRulePicker,
  VersionComputeProfilePicker,
  WebhookSubscriptionPicker,
} from "./StepReferencePickers";
import { UpstreamNodePicker } from "./UpstreamNodePicker";
import { VideoPicker } from "./VideoPicker";

/** The guided control a schema's `x-lodge-picker` names. Empty labels and
 *  reserved names come from the field's own schema annotations. */
export function ConfigPickerControl({
  picker,
  field,
  title,
  projectId,
  value,
  onChange,
  formValue,
}: {
  picker: NonNullable<ConnectorFieldSchema["x-lodge-picker"]>;
  field: ConnectorFieldSchema;
  title: string;
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
  formValue: Record<string, unknown>;
}) {
  const schemaEmpty = field["x-lodge-empty-label"];
  const common = { projectId, value, onChange };
  const labelled = { ...common, emptyLabel: schemaEmpty };
  const unscoped = { value, onChange, emptyLabel: schemaEmpty };
  const selectedEntityTypes = Array.isArray(formValue.entity_types)
    ? formValue.entity_types.filter((item): item is string => typeof item === "string")
    : undefined;
  const modelId = stringOrNull(formValue.model_id);
  switch (picker) {
    case "entity_type":
      return <EntityTypePicker {...common} />;
    case "entity_types":
      return <EntityTypesMultiPicker {...common} />;
    case "agent_task":
      return <AgentTaskPicker {...common} />;
    case "function":
      return <FunctionPicker {...common} />;
    case "operation_type":
      return <OperationTypePicker {...common} ariaLabel={title} />;
    case "object_state":
      return <ObjectStatePicker {...common} selectedEntityTypes={selectedEntityTypes} />;
    case "property_filters":
      return <PropertyFiltersBuilder {...common} selectedEntityTypes={selectedEntityTypes} />;
    case "linked_to":
      return <LinkedToBuilder {...common} />;
    case "notification_connection":
      return <NotificationConnectionPicker {...common} formValue={formValue} />;
    case "video":
      return <VideoPicker {...common} />;
    case "model":
      return <ModelPicker {...common} />;
    case "model_version":
      return <ModelVersionPicker modelId={modelId} value={value} onChange={onChange} />;
    case "approved_model_version":
      return <ApprovedModelVersionPicker {...labelled} />;
    case "compute_profile":
      return <ComputeProfilePicker modelId={modelId} value={value} onChange={onChange} />;
    case "version_compute_profile":
      // The step names only a version, so the model comes from that version.
      return (
        <VersionComputeProfilePicker
          {...common}
          versionId={stringOrNull(formValue.model_version_id)}
        />
      );
    case "datatable":
      return <DataTablePicker {...common} label={title} placeholder={schemaEmpty} />;
    case "datatables":
      return <DataTablesPicker {...common} />;
    case "mapping_template":
      return <MappingTemplatePicker {...labelled} />;
    case "upstream_node":
      return <UpstreamNodePicker {...unscoped} label={title} />;
    case "named_values":
      return (
        <NamedValuesEditor
          value={value}
          onChange={onChange}
          emptyText={schemaEmpty}
          reservedNames={field["x-lodge-reserved-names"] ?? []}
        />
      );
    case "quality_rule":
      return <QualityRulePicker {...unscoped} />;
    case "webhook_subscription":
      return <WebhookSubscriptionPicker {...labelled} />;
    case "alert_channel":
      return <AlertChannelPicker {...unscoped} />;
    case "writable_connection":
      // Rendered once for its four linked fields by ConnectorWriteTarget.
      return null;
  }
}

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}
