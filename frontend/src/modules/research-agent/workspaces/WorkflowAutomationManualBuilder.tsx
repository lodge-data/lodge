import { useCallback, useMemo, useState } from "react";
import { toast } from "sonner";

import type { SchemaFormValue } from "@/api/types";
import {
  AddConnectorDialog,
  type AddConnectorCreatePayload,
} from "@/modules/admin/connectors/AddConnectorDialog";
import {
  createPipelineNodeConnector,
  type AdminConnector,
  type ManagedPipelineDefinition,
  type ManagedPipelineGraphNode,
  type ManagedPipelineNodeTypeDefinition,
} from "@/modules/pipelines/api";
import {
  adminConnectorFromPipelineNode,
  buildConnectorCreateInitialConfig,
} from "@/modules/pipelines/pipelineDetailHelpers";
import type { TransformSummary } from "@/modules/transforms/api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function useWorkflowAutomationManualBuilder({
  definition,
  graphNodesByKey,
  nodeTypes,
  setConnectors,
  setTransforms,
  setDefinition,
  setSelectedNodeKey,
  reload,
}: {
  definition: ManagedPipelineDefinition | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  setConnectors: (
    update: (current: AdminConnector[]) => AdminConnector[],
  ) => void;
  setTransforms: (
    update: (current: TransformSummary[]) => TransformSummary[],
  ) => void;
  setDefinition: (definition: ManagedPipelineDefinition) => void;
  setSelectedNodeKey: (nodeKey: string | null) => void;
  reload: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [createConnectorOpen, setCreateConnectorOpen] = useState(false);
  const [createConnectorInitialType, setCreateConnectorInitialType] = useState<
    string | null
  >(null);
  const [createConnectorInitialConfig, setCreateConnectorInitialConfig] =
    useState<SchemaFormValue>({});
  const [createConnectorTargetNodeKey, setCreateConnectorTargetNodeKey] =
    useState<string | null>(null);

  const connectorDialogProjects = useMemo(
    () =>
      definition
        ? [{ id: definition.project_id, name: defineSourceText("Pipeline project") }]
        : [],
    [definition],
  );

  const openCreateConnector = useCallback(
    (connectorType: string | null | undefined, nodeKey: string) => {
      if (!definition) return;
      setCreateConnectorInitialType(connectorType ?? null);
      setCreateConnectorTargetNodeKey(nodeKey);
      setCreateConnectorInitialConfig(
        buildConnectorCreateInitialConfig({
          connectorType: connectorType ?? null,
          definition,
          graphNodesByKey,
          nodeKey,
          nodeTypes,
        }),
      );
      setCreateConnectorOpen(true);
    },
    [definition, graphNodesByKey, nodeTypes],
  );

  const closeCreateConnector = useCallback(() => {
    setCreateConnectorOpen(false);
    setCreateConnectorInitialType(null);
    setCreateConnectorInitialConfig({});
    setCreateConnectorTargetNodeKey(null);
  }, []);

  const createConnector = useCallback(
    async (payload: AddConnectorCreatePayload): Promise<AdminConnector> => {
      const targetNodeKey = createConnectorTargetNodeKey;
      if (!definition) {
        throw new Error(
          defineSourceText("The pipeline is no longer loaded. Reopen it and configure the connector node again."),
        );
      }
      if (payload.project_id !== definition.project_id) {
        throw new Error(
          defineSourceText("The connector must be created in this pipeline's project."),
        );
      }
      if (!targetNodeKey) {
        throw new Error(
          defineSourceText("Lodge lost the target pipeline node. Reopen the connector step and try again."),
        );
      }

      const result = await createPipelineNodeConnector(
        definition.id,
        targetNodeKey,
        {
          connector_type: payload.connector_type,
          display_name: payload.display_name,
          config: payload.config,
          credentials: payload.credentials,
          // The person chose this key in the dialog. Lodge never guesses one.
          reuse_credentials_from_connector_id:
            payload.reuse_credentials_from_connector_id ?? null,
          // The login and access chosen in the dialog, so the step's
          // connection matches what the review showed.
          account_id: payload.account_id ?? null,
          access: payload.access,
        },
      );
      const connector = adminConnectorFromPipelineNode(
        result.connector,
        connectorDialogProjects[0]?.name ?? "Pipeline project",
      );
      setConnectors((current) => {
        const withoutDuplicate = current.filter(
          (row) => row.id !== connector.id,
        );
        return [...withoutDuplicate, connector].sort((left, right) =>
          left.display_name.localeCompare(right.display_name),
        );
      });
      closeCreateConnector();
      setDefinition(result.definition);
      setSelectedNodeKey(targetNodeKey);
      toast.success(
        i18nT("{value0} node configured", { value0: connector.display_name }),
      );
      reload();
      return connector;
    },
    [closeCreateConnector, connectorDialogProjects, createConnectorTargetNodeKey, definition, i18nT, reload, setConnectors, setDefinition, setSelectedNodeKey],
  );

  const onTransformCreated = useCallback(
    (transform: TransformSummary) => {
      setTransforms((current) => {
        const withoutDuplicate = current.filter(
          (row) => row.id !== transform.id,
        );
        return [...withoutDuplicate, transform].sort((left, right) =>
          left.display_name.localeCompare(right.display_name),
        );
      });
    },
    [setTransforms],
  );

  const dialogs = definition ? (
    <>
      {createConnectorOpen ? (
        <AddConnectorDialog
          projects={connectorDialogProjects}
          initialProjectId={definition.project_id}
          initialConnectorType={createConnectorInitialType}
          initialConfig={createConnectorInitialConfig}
          lockProjectId
          mode="pipeline_node"
          oauthNext={`/projects/${definition.project_id}/automations/${definition.id}`}
          createConnector={createConnector}
          onClose={closeCreateConnector}
          onCreated={() => undefined}
        />
      ) : null}
    </>
  ) : null;

  return {
    dialogs,
    onTransformCreated,
    openCreateConnector,
  };
}
