import type { TransformSummary } from "@/modules/transforms/api";

import type {
  AdminConnector,
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineRunNodeRead,
  FunctionRead,
} from "./api";
import { ConnectorInspector } from "./inspectors/ConnectorInspector";
import { AgentTaskInspector } from "./inspectors/AgentTaskInspector";
import { FunctionInspector } from "./inspectors/FunctionInspector";
import { ReadOnlyNodeInspector } from "./inspectors/ReadOnlyNodeInspector";
import { TransformInspector } from "./inspectors/TransformInspector";

export function PipelineNodeInspectorRouter({
  projectId,
  definition,
  transforms,
  connectors,
  graphNodesByKey,
  nodeTypeDefinition,
  graphNode,
  node,
  runNode,
  onOpenChange,
  onCreateConnector,
  onTransformCreated,
  onDeleteStep,
  deletingStep,
  onDefinitionUpdated,
  onRunFromNode,
  onCancelRun,
  cancellingRun,
  canCancelRun,
  functionsById,
  onOpenFunctionEditor,
}: {
  projectId: string;
  definition: ManagedPipelineDefinition;
  transforms: TransformSummary[];
  connectors: AdminConnector[];
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
  graphNode: ManagedPipelineGraphNode | null;
  node: ManagedPipelineNodeRead;
  runNode: ManagedPipelineRunNodeRead | null;
  onOpenChange: (open: boolean) => void;
  onCreateConnector: (connectorType: string | null | undefined, nodeKey: string) => void;
  onTransformCreated: (transform: TransformSummary) => void;
  onDeleteStep: (node: ManagedPipelineNodeRead) => void;
  deletingStep: boolean;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onRunNode: (node: ManagedPipelineNodeRead) => void;
  onRunFromNode: (node: ManagedPipelineNodeRead) => void;
  onCancelRun?: () => void;
  cancellingRun?: boolean;
  canCancelRun?: boolean;
  functionsById?: Map<string, FunctionRead>;
  onOpenFunctionEditor?: (
    functionAsset: FunctionRead,
    node: ManagedPipelineNodeRead,
  ) => void;
}) {
  const props = {
    open: true,
    onOpenChange,
    nodeConfig: node.config ?? {},
    runNode,
    nodeKey: node.node_key,
    displayName: node.display_name || node.node_key,
  };

  if (node.node_type === "connector_sync") {
    return (
      <ConnectorInspector
        {...props}
        definition={definition}
        node={node}
        graphNode={graphNode}
        graphNodesByKey={graphNodesByKey}
        nodeTypeDefinition={nodeTypeDefinition}
        availableConnectors={connectors}
        onCreateConnector={(connectorType) =>
          onCreateConnector(connectorType, node.node_key)
        }
        onDefinitionUpdated={onDefinitionUpdated}
        onDeleteStep={() => onDeleteStep(node)}
        deletingStep={deletingStep}
        onRunStep={() => onRunFromNode(node)}
      />
    );
  }

  if (node.node_type === "transform_run") {
    return (
      <TransformInspector
        {...props}
        projectId={projectId}
        definition={definition}
        node={node}
        graphNode={graphNode}
        graphNodesByKey={graphNodesByKey}
        nodeTypeDefinition={nodeTypeDefinition}
        availableTransforms={transforms}
        onTransformCreated={onTransformCreated}
        onDefinitionUpdated={onDefinitionUpdated}
        onDeleteStep={() => onDeleteStep(node)}
        deletingStep={deletingStep}
        onRunStep={() => onRunFromNode(node)}
      />
    );
  }

  if (node.node_type === "agent_run") {
    return (
      <AgentTaskInspector
        open
        onOpenChange={onOpenChange}
        definition={definition}
        node={node}
        graphNode={graphNode}
        graphNodesByKey={graphNodesByKey}
        nodeTypeDefinition={nodeTypeDefinition}
        runNode={runNode}
        onDefinitionUpdated={onDefinitionUpdated}
        onDeleteStep={() => onDeleteStep(node)}
        deletingStep={deletingStep}
        onRunStep={() => onRunFromNode(node)}
        onCancelRun={onCancelRun}
        cancellingRun={cancellingRun ?? false}
        canCancelRun={canCancelRun ?? false}
      />
    );
  }

  if (node.node_type === "function_run") {
    const functionId = node.config?.function_id;
    const functionAsset =
      typeof functionId === "string" ? functionsById?.get(functionId) ?? null : null;
    if (functionAsset) {
      return (
        <FunctionInspector
          open
          onOpenChange={onOpenChange}
          definition={definition}
          node={node}
          functionAsset={functionAsset}
          graphNode={graphNode}
          graphNodesByKey={graphNodesByKey}
          nodeTypeDefinition={nodeTypeDefinition}
          runNode={runNode}
          onDefinitionUpdated={onDefinitionUpdated}
          onDeleteStep={() => onDeleteStep(node)}
          deletingStep={deletingStep}
          onRunStep={() => onRunFromNode(node)}
          onOpenFunctionEditor={onOpenFunctionEditor}
        />
      );
    }
  }

  return (
    <ReadOnlyNodeInspector
      {...props}
      nodeType={node.node_type}
      definition={definition}
      node={node}
      onDefinitionUpdated={onDefinitionUpdated}
      graphNode={graphNode}
      graphNodesByKey={graphNodesByKey}
      nodeTypeDefinition={nodeTypeDefinition}
      onDeleteStep={() => onDeleteStep(node)}
      deletingStep={deletingStep}
      onRunStep={() => onRunFromNode(node)}
    />
  );
}
