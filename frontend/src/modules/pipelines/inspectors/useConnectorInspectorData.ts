import { useEffect, useMemo, useState } from "react";

import type {
  AdminConnector,
  ConnectorTypeSpec,
  SchemaFormValue,
} from "@/api/types";
import type { SchemaFormDataTableOption } from "@/modules/admin/connectors/SchemaForm";
import { stripDisplayName } from "@/modules/admin/connectors/schemaUtils";
import {
  normalizeSchema,
  validateSchema,
} from "@/modules/admin/connectors/schemaValidation";
import {
  fetchProjectDataTables,
  type ProjectDataTableSummary,
} from "@/modules/transforms/api";

import {
  connectorDatatableBindingFields,
  reconcileConnectorBindingSelections,
} from "../connectorBindingFields";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
} from "../api";
import { getAdminConnector, getConnectorTypeSpec } from "../api";
import { eligibleUpstreamNodes } from "../pipelineDefinitionMutations";
import {
  bindingSelectionsFromNode,
  cleanConnectorProviderConfig,
  connectorRuntimeInputDetails,
  humanConnectorType,
  mergeDatatableOptions,
  normalizedBindingDraft,
  omitSchemaFields,
  nonEmptyRecordValue,
  sameStringSet,
  shallowRecordEqual,
  stripRuntimeFields,
  upstreamKeysFromNode,
} from "./connectorInspectorRuntime";
import { defineSourceText } from "@/lib/i18n";


interface Params {
  open: boolean;
  /** When the step's latest run finished; a change reloads the connector's sync status. */
  runCompletedAt?: string | null;
  /** Pipeline definition node carrying ``config.connector_id``. */
  nodeConfig: Record<string, unknown>;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  displayName: string;
  availableConnectors: AdminConnector[];
}

/**
 * Connector, spec, and pipeline-node draft state for {@link ConnectorInspector},
 * plus every dirty/derived value the render and the companion actions hook
 * need. Handlers that mutate this state live in
 * {@link useConnectorInspectorActions}.
 */
export function useConnectorInspectorData({
  open,
  nodeConfig,
  graphNodesByKey,
  definition,
  node,
  displayName,
  availableConnectors,
  runCompletedAt,
}: Params) {
  const connectorId =
    typeof nodeConfig.connector_id === "string"
      ? nodeConfig.connector_id
      : null;
  const shellConnectorType =
    typeof nodeConfig.connector_type === "string"
      ? nodeConfig.connector_type
      : null;
  const [connector, setConnector] = useState<AdminConnector | null>(null);
  const [spec, setSpec] = useState<ConnectorTypeSpec | null>(null);
  const [specError, setSpecError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savingAllChanges, setSavingAllChanges] = useState(false);
  const [savingExistingConnector, setSavingExistingConnector] = useState(false);
  const [providerConfig, setProviderConfig] = useState<SchemaFormValue>({});
  const [credentials, setCredentials] = useState<SchemaFormValue>({});
  const [credentialError, setCredentialError] = useState<string | null>(null);
  const [savingCredentials, setSavingCredentials] = useState(false);
  const [purgingData, setPurgingData] = useState(false);
  const [stepName, setStepName] = useState(displayName);
  const [upstreamDraft, setUpstreamDraft] = useState<string[]>(() =>
    upstreamKeysFromNode(node),
  );
  const [bindingDraft, setBindingDraft] = useState<Record<string, string>>(() =>
    bindingSelectionsFromNode(node),
  );
  const [existingConnectorId, setExistingConnectorId] = useState("");
  const [datatables, setDatatables] = useState<ProjectDataTableSummary[]>([]);
  const [datatablesLoading, setDatatablesLoading] = useState(false);
  const eligibleUpstreams = useMemo(
    () => eligibleUpstreamNodes(definition, node),
    [definition, node],
  );
  const sortedEligibleUpstreams = useMemo(
    () =>
      [...eligibleUpstreams].sort((left, right) => {
        const leftSelected = upstreamDraft.includes(left.node_key);
        const rightSelected = upstreamDraft.includes(right.node_key);
        if (leftSelected !== rightSelected) return leftSelected ? -1 : 1;
        return (left.display_name || left.node_key).localeCompare(
          right.display_name || right.node_key,
        );
      }),
    [eligibleUpstreams, upstreamDraft],
  );
  const compatibleExistingConnectors = useMemo(
    () =>
      availableConnectors
        .filter(
          (candidate) =>
            candidate.project_id === definition.project_id &&
            (shellConnectorType
              ? candidate.connector_type === shellConnectorType
              : true),
        )
        .sort((left, right) =>
          left.display_name.localeCompare(right.display_name),
        ),
    [availableConnectors, definition.project_id, shellConnectorType],
  );
  const editableSchema = useMemo(
    () => (spec ? stripDisplayName(spec.config_schema) : null),
    [spec],
  );
  const savedProviderConfig = useMemo(() => {
    const raw = (nonEmptyRecordValue(nodeConfig.connector_config) ??
      connector?.config_json ??
      {}) as SchemaFormValue;
    return editableSchema ? normalizeSchema(editableSchema, raw) : raw;
  }, [connector?.config_json, editableSchema, nodeConfig.connector_config]);
  const connectorTypeForSpec =
    connector?.connector_type ?? shellConnectorType ?? null;
  const bindingFields = useMemo(
    () => connectorDatatableBindingFields(spec),
    [spec],
  );
  const datatableOptions = useMemo<SchemaFormDataTableOption[]>(
    () =>
      datatables.map((table) => ({
        id: table.id,
        displayName: table.display_name,
        columns: table.columns,
        rowCount: table.row_count,
      })),
    [datatables],
  );
  const selectedBindings = useMemo(
    () => normalizedBindingDraft(bindingDraft, upstreamDraft),
    [bindingDraft, upstreamDraft],
  );
  const runtimeInputDetails = useMemo(
    () =>
      connectorRuntimeInputDetails({
        bindings: selectedBindings,
        bindingFields,
        datatableOptions,
        definition,
        graphNodesByKey,
      }),
    [
      bindingFields,
      datatableOptions,
      definition,
      graphNodesByKey,
      selectedBindings,
    ],
  );
  const runtimeBoundFields = useMemo(
    () => new Set(runtimeInputDetails.map((detail) => detail.configField)),
    [runtimeInputDetails],
  );
  const runtimeFieldValues = useMemo(
    () =>
      Object.fromEntries(
        runtimeInputDetails
          .filter((detail) => detail.datatableOption)
          .map((detail) => [detail.configField, detail.datatableOption!.id]),
      ) as SchemaFormValue,
    [runtimeInputDetails],
  );
  const schemaDatatableOptions = useMemo(
    () => mergeDatatableOptions(datatableOptions, runtimeInputDetails),
    [datatableOptions, runtimeInputDetails],
  );
  const schemaFormProviderConfig = useMemo(
    () => ({ ...providerConfig, ...runtimeFieldValues }),
    [providerConfig, runtimeFieldValues],
  );
  const editableManualSchema = useMemo(
    () =>
      editableSchema
        ? omitSchemaFields(editableSchema, runtimeBoundFields)
        : null,
    [editableSchema, runtimeBoundFields],
  );

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch-on-open pattern; only fires on the abortable fetchProjectDataTables call below (pre-existing behavior, flagged only after this file was split out)
    setDatatablesLoading(true);
    fetchProjectDataTables(definition.project_id, controller.signal)
      .then((rows) => setDatatables(rows))
      .catch((err) => {
        if ((err as { name?: string }).name !== "AbortError") {
          setDatatables([]);
        }
      })
      .finally(() => setDatatablesLoading(false));
    return () => controller.abort();
  }, [definition.project_id, open]);

  useEffect(() => {
    if (!open) return;
    if (!connectorId) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- resets connector state when the config no longer names one; pre-existing behavior, flagged only after this file was split out
      setConnector(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setConnector(null);
    setError(null);
    getAdminConnector(connectorId)
      .then((data) => {
        if (cancelled) return;
        setConnector(data);
        setProviderConfig(
          (nonEmptyRecordValue(nodeConfig.connector_config) ??
            data.config_json ??
            {}) as SchemaFormValue,
        );
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setConnector(null);
        setError(
          err instanceof Error ? err.message : defineSourceText("Failed to load connector"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [open, connectorId, nodeConfig.connector_config]);

  // A run that finishes while the inspector is open changes the connector's
  // last sync and failure count. Reload only the connector, so settings being
  // edited are kept.
  useEffect(() => {
    if (!open || !connectorId || !runCompletedAt) return;
    let cancelled = false;
    getAdminConnector(connectorId)
      .then((data) => {
        if (!cancelled) setConnector(data);
      })
      .catch((err) => {
        if (!cancelled)
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to load connector"),
          );
      });
    return () => {
      cancelled = true;
    };
  }, [open, connectorId, runCompletedAt]);

  useEffect(() => {
    if (!open || !connectorTypeForSpec) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- resets spec state when there is no connector type to look up; pre-existing behavior, flagged only after this file was split out
      setSpec(null);
      setSpecError(null);
      return;
    }
    let cancelled = false;
    setSpec(null);
    setSpecError(null);
    getConnectorTypeSpec(connectorTypeForSpec)
      .then((data) => {
        if (cancelled) return;
        setSpec(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setSpecError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load connector settings schema"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [connectorTypeForSpec, open]);

  useEffect(() => {
    if (!open) return;
    if (!editableSchema) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- synchronizes the provider-config draft with the saved value when there is no schema to normalize against; pre-existing behavior, flagged only after this file was split out
      setProviderConfig(savedProviderConfig);
      return;
    }
    setProviderConfig(normalizeSchema(editableSchema, savedProviderConfig));
  }, [connectorId, editableSchema, node.node_key, open, savedProviderConfig]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- resyncs the node-editing draft (step name/upstreams/bindings) whenever the underlying node changes; pre-existing behavior, flagged only after this file was split out
    setStepName(displayName);
    setUpstreamDraft(upstreamKeysFromNode(node));
    setBindingDraft(bindingSelectionsFromNode(node));
  }, [connectorId, displayName, node]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- defaults the existing-connector picker to the first compatible option whenever the list changes; pre-existing behavior, flagged only after this file was split out
    setExistingConnectorId(compatibleExistingConnectors[0]?.id ?? "");
  }, [compatibleExistingConnectors]);

  useEffect(() => {
    if (!open || bindingFields.length === 0 || upstreamDraft.length === 0)
      return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reconciles binding selections against the current upstream/field set; pre-existing behavior, flagged only after this file was split out
    setBindingDraft((current) => {
      const next = reconcileConnectorBindingSelections(
        upstreamDraft,
        current,
        bindingFields,
      );
      return shallowRecordEqual(current, next) ? current : next;
    });
  }, [bindingFields, open, upstreamDraft]);

  const providerErrors = useMemo(
    () =>
      editableManualSchema
        ? validateSchema(
            editableManualSchema,
            cleanConnectorProviderConfig(
              stripRuntimeFields(providerConfig, runtimeBoundFields),
            ),
          )
        : {},
    [editableManualSchema, providerConfig, runtimeBoundFields],
  );
  const persistedProviderConfig = cleanConnectorProviderConfig(
    stripRuntimeFields(providerConfig, runtimeBoundFields),
  );
  const persistedSavedProviderConfig = cleanConnectorProviderConfig(
    stripRuntimeFields(savedProviderConfig, runtimeBoundFields),
  );
  const providerConfigDirty =
    !!connector &&
    JSON.stringify(persistedProviderConfig) !==
      JSON.stringify(persistedSavedProviderConfig);
  const credentialErrors = useMemo(
    () => (spec ? validateSchema(spec.credentials_schema, credentials) : {}),
    [credentials, spec],
  );
  const hasCredentialFields =
    !!spec && Object.keys(spec.credentials_schema.properties ?? {}).length > 0;
  const credentialsDirty =
    hasCredentialFields &&
    Object.keys(credentials).some((key) => {
      const value = credentials[key];
      return (
        value !== null && value !== undefined && String(value).trim() !== ""
      );
    });
  const stepDirty =
    stepName.trim() !== (node.display_name || node.node_key) ||
    !sameStringSet(upstreamDraft, upstreamKeysFromNode(node)) ||
    JSON.stringify(selectedBindings) !==
      JSON.stringify(
        normalizedBindingDraft(
          bindingSelectionsFromNode(node),
          upstreamKeysFromNode(node),
        ),
      );
  const hasUnsavedChanges =
    providerConfigDirty || stepDirty || credentialsDirty;
  const savingAny =
    savingAllChanges ||
    savingExistingConnector ||
    savingCredentials ||
    purgingData;

  const shellLabel =
    spec?.display_name ?? humanConnectorType(shellConnectorType);

  return {
    connectorId,
    shellConnectorType,
    connector,
    setConnector,
    spec,
    specError,
    error,
    savingAllChanges,
    setSavingAllChanges,
    savingExistingConnector,
    setSavingExistingConnector,
    providerConfig,
    setProviderConfig,
    credentials,
    setCredentials,
    credentialError,
    setCredentialError,
    savingCredentials,
    setSavingCredentials,
    purgingData,
    setPurgingData,
    stepName,
    setStepName,
    upstreamDraft,
    setUpstreamDraft,
    bindingDraft,
    setBindingDraft,
    existingConnectorId,
    setExistingConnectorId,
    datatablesLoading,
    sortedEligibleUpstreams,
    compatibleExistingConnectors,
    editableSchema,
    bindingFields,
    schemaDatatableOptions,
    schemaFormProviderConfig,
    selectedBindings,
    persistedProviderConfig,
    providerErrors,
    persistedSavedProviderConfig,
    providerConfigDirty,
    credentialErrors,
    hasCredentialFields,
    credentialsDirty,
    stepDirty,
    hasUnsavedChanges,
    savingAny,
    runtimeInputDetails,
    runtimeBoundFields,
    shellLabel,
  };
}
