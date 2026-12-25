import { useMemo } from "react";
import { useStepConnection } from "./useStepConnection";
/**
 * Inspector pane for a ``connector_sync`` node.
 *
 * Surfaces the underlying ConnectorConfig as a readable status page —
 * what the connector is, when it last synced, what failed last, and
 * the provider-config, credentials, and pipeline-node
 * knobs an operator wants to flip without leaving the pipeline view.
 */

import type { AdminConnector } from "@/api/types";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineRunNodeRead,
} from "../api";
import { Inspector, InspectorBody } from "./Inspector";
import { NodeContractPanel } from "./NodeContractPanel";
import { StepOutputFolderSection } from "./StepOutputFolderSection";
import { ConnectorInspectorHeader } from "./ConnectorInspectorHeader";
import { ConnectorInspectorUnconfiguredSection } from "./ConnectorInspectorUnconfiguredSection";
import { ConnectorInspectorNodeSection } from "./ConnectorInspectorNodeSection";
import { ConnectorInspectorSyncSection } from "./ConnectorInspectorSyncSection";
import { ConnectorInspectorSettingsSection } from "./ConnectorInspectorSettingsSection";
import { FooterSave } from "./inspectorFooterSaves";
import { StepModalFooter } from "./StepModalFooter";
import { useConnectorInspectorData } from "./useConnectorInspectorData";
import { useConnectorInspectorActions } from "./useConnectorInspectorActions";
import { stripRuntimeFields } from "./connectorInspectorRuntime";
import { PipelineStepContext } from "./pipelineStepContext";
import { useI18n } from "@/lib/i18n";
import { MACHINE_TELEMETRY_CONNECTOR_TYPE } from "@/modules/machine-intake/api";
import { MachineTelemetryLiveSection } from "@/modules/machine-intake/MachineTelemetryLiveSection";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Pipeline definition node carrying ``config.connector_id``. */
  nodeConfig: Record<string, unknown>;
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  onCreateConnector?: (connectorType?: string | null) => void;
  /** Run node — surfaces last-run counts. Optional (Design tab passes null). */
  runNode?: ManagedPipelineRunNodeRead | null;
  nodeKey: string;
  displayName: string;
  availableConnectors: AdminConnector[];
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onDeleteStep: () => void;
  deletingStep: boolean;
  onRunStep: () => void;
}

export function ConnectorInspector({
  open,
  onOpenChange,
  nodeConfig,
  graphNode,
  graphNodesByKey,
  nodeTypeDefinition,
  definition,
  node,
  onCreateConnector,
  runNode,
  nodeKey,
  displayName,
  availableConnectors,
  onDefinitionUpdated,
  onDeleteStep,
  deletingStep,
  onRunStep,
}: Props) {
  const { t: i18nT } = useI18n();
  // Lets a setting bound to the trigger pick among the trigger's own fields.
  const stepContext = useMemo(
    () => ({ definition, nodeKey }),
    [definition, nodeKey],
  );
  const data = useConnectorInspectorData({
    open,
    nodeConfig,
    graphNodesByKey,
    definition,
    node,
    displayName,
    availableConnectors,
    runCompletedAt: runNode?.completed_at ?? null,
  });
  const actions = useConnectorInspectorActions({
    nodeConfig,
    definition,
    node,
    displayName,
    onDefinitionUpdated,
    connector: data.connector,
    setConnector: data.setConnector,
    spec: data.spec,
    editableSchema: data.editableSchema,
    providerErrors: data.providerErrors,
    stepName: data.stepName,
    setStepName: data.setStepName,
    upstreamDraft: data.upstreamDraft,
    setUpstreamDraft: data.setUpstreamDraft,
    setBindingDraft: data.setBindingDraft,
    selectedBindings: data.selectedBindings,
    persistedProviderConfig: data.persistedProviderConfig,
    setProviderConfig: data.setProviderConfig,
    providerConfigDirty: data.providerConfigDirty,
    stepDirty: data.stepDirty,
    credentials: data.credentials,
    setCredentials: data.setCredentials,
    credentialErrors: data.credentialErrors,
    hasCredentialFields: data.hasCredentialFields,
    credentialsDirty: data.credentialsDirty,
    setCredentialError: data.setCredentialError,
    setSavingCredentials: data.setSavingCredentials,
    hasUnsavedChanges: data.hasUnsavedChanges,
    setSavingAllChanges: data.setSavingAllChanges,
    existingConnectorId: data.existingConnectorId,
    compatibleExistingConnectors: data.compatibleExistingConnectors,
    setSavingExistingConnector: data.setSavingExistingConnector,
    setPurgingData: data.setPurgingData,
  });

  const stepConnection = useStepConnection({
    definition,
    node,
    onDefinitionUpdated,
    onRunStep,
    hasUnsavedChanges: data.hasUnsavedChanges,
    provider:
      data.connector?.connector_type ?? data.shellConnectorType ?? undefined,
  });

  return (
    <Inspector open={open} onOpenChange={onOpenChange}>
      <ConnectorInspectorHeader
        connector={data.connector}
        spec={data.spec}
        shellConnectorType={data.shellConnectorType}
        displayName={displayName}
      />

      <InspectorBody>
        {stepConnection.dialog}
        <FooterSave
          id="connector-step"
          label={i18nT("Save changes")}
          dirty={data.hasUnsavedChanges}
          saving={data.savingAllChanges}
          save={actions.handleSaveAllChanges}
        />
        {data.error && (
          <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
            {data.error}
          </div>
        )}
        {!data.connectorId && data.specError && (
          <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-label text-amber-800 dark:text-amber-100">
            {data.specError}
          </div>
        )}
        <NodeContractPanel
          node={node}
          definition={definition}
          graphNode={graphNode}
          graphNodesByKey={graphNodesByKey}
          nodeTypeDefinition={nodeTypeDefinition}
        />
        {/* Unconfigured, the section below offers the sign-in flow itself:
            a second "Connect account" box above it read as the default path
            even when the project already had a working connection. */}
        {data.connector || (!data.connectorId && !data.specError)
          ? null
          : stepConnection.control}
        {!data.connectorId && !data.specError && (
          <ConnectorInspectorUnconfiguredSection
            shellLabel={data.shellLabel}
            compatibleExistingConnectors={data.compatibleExistingConnectors}
            existingConnectorId={data.existingConnectorId}
            onExistingConnectorIdChange={data.setExistingConnectorId}
            savingExistingConnector={data.savingExistingConnector}
            onUseExistingConnector={() =>
              void actions.handleUseExistingConnector()
            }
            onCreateConnector={onCreateConnector}
            connectAccountButton={stepConnection.button}
            shellConnectorType={data.shellConnectorType}
          />
        )}
        {!data.connector && !data.error && data.connectorId && (
          <div className="text-sm text-muted-foreground">
            {i18nT("Loading connector…")}
          </div>
        )}

        {data.connector && (
          <>
            <ConnectorInspectorNodeSection
              connector={data.connector}
              hasCredentialFields={data.hasCredentialFields}
              connectionAction={stepConnection.button}
              stepName={data.stepName}
              onStepNameChange={data.setStepName}
              savingAny={data.savingAny}
              sortedEligibleUpstreams={data.sortedEligibleUpstreams}
              upstreamDraft={data.upstreamDraft}
              onToggleUpstream={actions.toggleUpstream}
              bindingFields={data.bindingFields}
              bindingDraft={data.bindingDraft}
              onBindingDraftChange={(upstreamNodeKey, configField) =>
                data.setBindingDraft((current) => ({
                  ...current,
                  [upstreamNodeKey]: configField,
                }))
              }
              stepDirty={data.stepDirty}
              onResetStepDraft={actions.resetStepDraft}
            />

            {data.connector.connector_type ===
            MACHINE_TELEMETRY_CONNECTOR_TYPE ? (
              <MachineTelemetryLiveSection
                connectorId={data.connector.id}
                connectorName={data.connector.display_name}
              />
            ) : null}

            <PipelineStepContext.Provider value={stepContext}>
              <ConnectorInspectorSettingsSection
                connector={data.connector}
                spec={data.spec}
                specError={data.specError}
                nodeKey={nodeKey}
                hasCredentialFields={data.hasCredentialFields}
                credentials={data.credentials}
                onCredentialsChange={data.setCredentials}
                credentialErrors={data.credentialErrors}
                credentialError={data.credentialError}
                credentialsDirty={data.credentialsDirty}
                savingCredentials={data.savingCredentials}
                onSaveCredentials={() => void actions.handleSaveCredentials()}
                editableSchema={data.editableSchema}
                runtimeInputDetails={data.runtimeInputDetails}
                schemaFormProviderConfig={data.schemaFormProviderConfig}
                onProviderConfigChange={(next) =>
                  data.setProviderConfig(
                    stripRuntimeFields(next, data.runtimeBoundFields),
                  )
                }
                providerErrors={data.providerErrors}
                schemaDatatableOptions={data.schemaDatatableOptions}
                datatablesLoading={data.datatablesLoading}
                runtimeBoundFields={data.runtimeBoundFields}
                providerConfigDirty={data.providerConfigDirty}
                onResetProviderConfig={() =>
                  data.setProviderConfig(data.persistedSavedProviderConfig)
                }
                savingAny={data.savingAny}
                providerConfig={data.providerConfig}
                savedProviderConfig={data.persistedSavedProviderConfig}
              />
            </PipelineStepContext.Provider>
            <StepOutputFolderSection
              definition={definition}
              node={node}
              onDefinitionUpdated={onDefinitionUpdated}
            />
            <ConnectorInspectorSyncSection
              connector={data.connector}
              runNode={runNode}
              definition={definition}
              savingAny={data.savingAny}
              purgingData={data.purgingData}
              onPurgeConnectorData={() =>
                void actions.handlePurgeConnectorData()
              }
            />
          </>
        )}
      </InspectorBody>

      <StepModalFooter
        definition={definition}
        node={node}
        onDefinitionUpdated={onDefinitionUpdated}
        nodeTypeDefinition={nodeTypeDefinition}
        onDeleteStep={onDeleteStep}
        deletingStep={deletingStep}
        busy={data.savingAny}
        run={{
          onRun: stepConnection.run,
          blockedReason: data.connector
            ? null
            : i18nT("Connect an account before running this step."),
        }}
        onClose={() => onOpenChange(false)}
      />
    </Inspector>
  );
}
