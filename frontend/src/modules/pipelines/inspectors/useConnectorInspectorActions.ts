import type { Dispatch, SetStateAction } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import type {
  AdminConnector,
  ConnectorTypeSpec,
  SchemaFormValue,
} from "@/api/types";
import { useConfirm } from "@/providers/ConfirmProvider";
import { extractErrorMessage } from "@/modules/admin/connectors/schemaUtils";
import { normalizeSchema } from "@/modules/admin/connectors/schemaValidation";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
} from "../api";
import {
  bindPipelineNodeConnector,
  getAdminConnector,
  updateManagedPipelineDefinition,
} from "../api";
import { updateConnectorPipelineNode } from "../pipelineDefinitionMutations";
import {
  bindingSelectionsFromNode,
  recordValue,
  upstreamKeysFromNode,
} from "./connectorInspectorRuntime";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

interface ConnectorPurgeResult {
  documents_deleted: number;
  chunks_deleted: number;
  tables_deleted: number;
  documents_to_delete: number;
  chunks_to_delete: number;
  tables_to_delete: number;
  ontology_entities_archived?: number;
  ontology_entities_to_archive?: number;
  ontology_relationships_deleted?: number;
  ontology_relationships_to_delete?: number;
}

interface Params {
  nodeConfig: Record<string, unknown>;
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  displayName: string;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  connector: AdminConnector | null;
  setConnector: (connector: AdminConnector | null) => void;
  spec: ConnectorTypeSpec | null;
  editableSchema: ConnectorTypeSpec["config_schema"] | null;
  providerErrors: Record<string, string>;
  stepName: string;
  setStepName: (value: string) => void;
  upstreamDraft: string[];
  setUpstreamDraft: Dispatch<SetStateAction<string[]>>;
  setBindingDraft: Dispatch<SetStateAction<Record<string, string>>>;
  selectedBindings: Record<string, string>;
  persistedProviderConfig: SchemaFormValue;
  setProviderConfig: (value: SchemaFormValue) => void;
  providerConfigDirty: boolean;
  stepDirty: boolean;
  credentials: SchemaFormValue;
  setCredentials: (value: SchemaFormValue) => void;
  credentialErrors: Record<string, string>;
  hasCredentialFields: boolean;
  credentialsDirty: boolean;
  setCredentialError: (value: string | null) => void;
  setSavingCredentials: (value: boolean) => void;
  hasUnsavedChanges: boolean;
  setSavingAllChanges: (value: boolean) => void;
  existingConnectorId: string;
  compatibleExistingConnectors: AdminConnector[];
  setSavingExistingConnector: (value: boolean) => void;
  setPurgingData: (value: boolean) => void;
}

/**
 * Handlers that mutate the state produced by {@link useConnectorInspectorData}.
 * Split out purely to keep each file under the house line-count bar; every
 * body below is unchanged from the original single-hook implementation.
 */
export function useConnectorInspectorActions({
  nodeConfig,
  definition,
  node,
  displayName,
  onDefinitionUpdated,
  connector,
  setConnector,
  spec,
  editableSchema,
  providerErrors,
  stepName,
  setStepName,
  upstreamDraft,
  setUpstreamDraft,
  setBindingDraft,
  selectedBindings,
  persistedProviderConfig,
  setProviderConfig,
  providerConfigDirty,
  stepDirty,
  credentials,
  setCredentials,
  credentialErrors,
  hasCredentialFields,
  credentialsDirty,
  setCredentialError,
  setSavingCredentials,
  hasUnsavedChanges,
  setSavingAllChanges,
  existingConnectorId,
  compatibleExistingConnectors,
  setSavingExistingConnector,
  setPurgingData,
}: Params) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();

  const saveConnectorNodeChanges = async () => {
    if (!connector || !editableSchema) return;
    if (Object.keys(providerErrors).length > 0) {
      toast.error(
        i18nT("Fix the highlighted connector settings before saving"),
      );
      return;
    }
    const nodes = updateConnectorPipelineNode(definition, node.node_key, {
      displayName: stepName,
      enabled: node.enabled,
      upstreamNodeKeys: upstreamDraft,
      datatableBindings: Object.entries(selectedBindings).map(
        ([upstreamNodeKey, configField]) => ({
          upstreamNodeKey,
          configField,
        }),
      ),
      connectorConfig: persistedProviderConfig,
    });
    const updated = await updateManagedPipelineDefinition(definition.id, {
      nodes,
    });
    onDefinitionUpdated(updated);
    setProviderConfig(normalizeSchema(editableSchema, persistedProviderConfig));
  };

  const handleSaveCredentials = async () => {
    if (!connector || !spec || !hasCredentialFields) return;
    setCredentialError(null);
    if (Object.keys(credentialErrors).length > 0) {
      setCredentialError(
        defineSourceText("Fill in the required credential fields before saving"),
      );
      return;
    }
    setSavingCredentials(true);
    try {
      await apiFetch(`/connectors/${connector.id}/credentials`, {
        method: "POST",
        body: JSON.stringify({ credentials }),
      });
      setCredentials({});
      const refreshed = await getAdminConnector(connector.id);
      setConnector(refreshed);
      toast.success(i18nT("Connector credentials saved"));
    } catch (err) {
      setCredentialError(
        extractErrorMessage(err, "Failed to save credentials"),
      );
    } finally {
      setSavingCredentials(false);
    }
  };

  const handleSaveAllChanges = async () => {
    if (!hasUnsavedChanges) return;
    if (providerConfigDirty || stepDirty) {
      if (!connector || !editableSchema) {
        toast.error(i18nT("This connector node is not ready to save yet"));
        return;
      }
      if (Object.keys(providerErrors).length > 0) {
        toast.error(
          i18nT("Fix the highlighted connector settings before saving"),
        );
        return;
      }
    }
    if (credentialsDirty && Object.keys(credentialErrors).length > 0) {
      setCredentialError(
        defineSourceText("Fill in the required credential fields before saving"),
      );
      return;
    }
    setSavingAllChanges(true);
    try {
      if (providerConfigDirty || stepDirty) {
        await saveConnectorNodeChanges();
      }
      if (credentialsDirty && connector) {
        await apiFetch(`/connectors/${connector.id}/credentials`, {
          method: "POST",
          body: JSON.stringify({ credentials }),
        });
        setCredentials({});
        const refreshed = await getAdminConnector(connector.id);
        setConnector(refreshed);
      }
      toast.success(i18nT("Connector changes saved"));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save connector changes"),
      );
    } finally {
      setSavingAllChanges(false);
    }
  };

  const handleUseExistingConnector = async () => {
    const selected = compatibleExistingConnectors.find(
      (candidate) => candidate.id === existingConnectorId,
    );
    if (!selected) {
      toast.error(i18nT("Select an existing connector first"));
      return;
    }
    setSavingExistingConnector(true);
    try {
      // Without step-owned settings the server copies the connection's own,
      // keeping only the keys a step may carry. Its connection-level keys
      // (picked-folder labels) used to come back as "unknown keys".
      const stepSettings = recordValue(nodeConfig.connector_config);
      const result = await bindPipelineNodeConnector(
        definition.id,
        node.node_key,
        stepSettings
          ? { connector_id: selected.id, connector_config: stepSettings }
          : { connector_id: selected.id },
      );
      const boundNode = result.definition.nodes.find(
        (item) => item.node_key === node.node_key,
      );
      setConnector(selected);
      setProviderConfig(
        (recordValue(boundNode?.config?.connector_config) ??
          {}) as SchemaFormValue,
      );
      onDefinitionUpdated(result.definition);
      toast.success(
        i18nT("{value0} connected to this step", {
          value0: selected.display_name,
        }),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to attach existing connector"),
      );
    } finally {
      setSavingExistingConnector(false);
    }
  };

  const handlePurgeConnectorData = async () => {
    if (!connector) return;
    setPurgingData(true);
    try {
      const preview = await apiFetch<ConnectorPurgeResult>(
        `/connectors/${connector.id}/purge-data`,
        {
          method: "POST",
          body: JSON.stringify({ dry_run: true }),
        },
      );
      const confirmed = await confirm({
        title: defineText("Purge data from {value0}?", {
          value0: connector.display_name,
        }),
        description: [
          "This removes data materialized by this connector, but keeps the connector and pipeline node.",
          `Documents: ${preview.documents_to_delete.toLocaleString(getActiveLocale())}`,
          `Chunks: ${preview.chunks_to_delete.toLocaleString(getActiveLocale())}`,
          `Tables: ${preview.tables_to_delete.toLocaleString(getActiveLocale())}`,
          `Ontology facts: ${(preview.ontology_entities_to_archive ?? 0).toLocaleString(getActiveLocale())} entities, ${(preview.ontology_relationships_to_delete ?? 0).toLocaleString(getActiveLocale())} relationships`,
        ].join("\n"),
        confirmLabel: i18nT("Purge data"),
        variant: "destructive",
        requireText: connector.display_name,
      });
      if (!confirmed) return;
      const result = await apiFetch<ConnectorPurgeResult>(
        `/connectors/${connector.id}/purge-data`,
        {
          method: "POST",
          body: JSON.stringify({ dry_run: false }),
        },
      );
      toast.success(
        i18nT("Purged {value0} documents and {value1} tables", {
          value0: result.documents_deleted.toLocaleString(getActiveLocale()),
          value1: result.tables_deleted.toLocaleString(getActiveLocale()),
        }),
      );
      const refreshed = await getAdminConnector(connector.id);
      setConnector(refreshed);
    } catch (err) {
      toast.error(extractErrorMessage(err, "Failed to purge connector data"));
    } finally {
      setPurgingData(false);
    }
  };

  const toggleUpstream = (upstreamNodeKey: string, checked: boolean) => {
    setUpstreamDraft((current) => {
      if (checked)
        return current.includes(upstreamNodeKey)
          ? current
          : [...current, upstreamNodeKey];
      return current.filter((key) => key !== upstreamNodeKey);
    });
    if (!checked) {
      setBindingDraft((current) => {
        const next = { ...current };
        delete next[upstreamNodeKey];
        return next;
      });
    }
  };

  const resetStepDraft = () => {
    setStepName(displayName);
    setUpstreamDraft(upstreamKeysFromNode(node));
    setBindingDraft(bindingSelectionsFromNode(node));
  };

  return {
    handleSaveCredentials,
    handleSaveAllChanges,
    handleUseExistingConnector,
    handlePurgeConnectorData,
    toggleUpstream,
    resetStepDraft,
  };
}
