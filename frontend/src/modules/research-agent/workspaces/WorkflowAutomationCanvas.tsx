import type { AdminConnector } from "@/api/types";
import {
  PipelineCanvas,
  type PipelineCanvasPosition,
} from "@/modules/pipelines/PipelineCanvas";
import {
  IconClockPlay,
  IconFileText,
  IconPlug,
  IconPlus,
} from "@tabler/icons-react";
import { newStartCondition } from "@/modules/pipelines/startConditions/triggerSpecs";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineRunNodeRead,
} from "@/modules/pipelines/api";
import { useI18n } from "@/lib/i18n";

export function WorkflowAutomationCanvas({
  definition,
  graphNodesByKey,
  runNodesByKey,
  connectorsById,
  nodeTypes,
  onSelectNode,
  onSelectTrigger,
  onMoveNode,
  onConnectNodes,
  onDisconnectNodes,
  onDeleteNode,
  onRunNode,
  onRunFromNode,
  onAddConnector,
  onAddOutput,
  onAddTransform,
}: {
  definition: ManagedPipelineDefinition;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  runNodesByKey: Map<string, ManagedPipelineRunNodeRead>;
  connectorsById: Map<string, AdminConnector>;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  onSelectNode: (node: ManagedPipelineNodeRead) => void;
  onSelectTrigger?: (
    trigger: ManagedPipelineDefinition["triggers"][number],
  ) => void;
  onMoveNode?: (nodeKey: string, position: { x: number; y: number }) => void;
  onConnectNodes?: (sourceNodeKey: string, targetNodeKey: string) => void;
  onDisconnectNodes?: (sourceNodeKey: string, targetNodeKey: string) => void;
  onDeleteNode?: (node: ManagedPipelineNodeRead) => void;
  onRunNode?: (node: ManagedPipelineNodeRead) => void;
  onRunFromNode?: (node: ManagedPipelineNodeRead) => void;
  onAddConnector?: (position?: PipelineCanvasPosition | null) => void;
  onAddOutput?: (position?: PipelineCanvasPosition | null) => void;
  onAddTransform?: (position?: PipelineCanvasPosition | null) => void;
}) {
  const { t: i18nT } = useI18n();
  const addStartCondition = onSelectTrigger
    ? (position?: PipelineCanvasPosition | null) =>
        onSelectTrigger(newStartCondition(definition, position ?? null))
    : undefined;
  return (
    <PipelineCanvas
      projectId={definition.project_id}
      orderedNodes={definition.nodes}
      triggers={definition.triggers}
      triggersEnabled={definition.triggers_enabled}
      graphNodesByKey={graphNodesByKey}
      runNodesByKey={runNodesByKey}
      connectorsById={connectorsById}
      nodeTypes={nodeTypes}
      transforms={[]}
      onSelect={onSelectNode}
      onSelectTrigger={onSelectTrigger}
      onAddStartCondition={addStartCondition && (() => addStartCondition(null))}
      onMoveNode={onMoveNode}
      onConnectNodes={onConnectNodes}
      onDisconnectNodes={onDisconnectNodes}
      onDeleteNode={onDeleteNode}
      onRunNode={onRunNode}
      onRunFromNode={onRunFromNode}
      createActions={[
        ...(addStartCondition
          ? [
              {
                label: i18nT("Add start condition"),
                icon: <IconClockPlay className="h-4 w-4" />,
                onSelect: addStartCondition,
              },
            ]
          : []),
        ...(onAddConnector
          ? [
              {
                label: i18nT("Add connector node"),
                icon: <IconPlug className="h-4 w-4" />,
                onSelect: onAddConnector,
              },
            ]
          : []),
        ...(onAddOutput
          ? [
              {
                label: i18nT("Add output step"),
                icon: <IconFileText className="h-4 w-4" />,
                onSelect: onAddOutput,
              },
            ]
          : []),
        ...(onAddTransform
          ? [
              {
                label: i18nT("Add step"),
                icon: <IconPlus className="h-4 w-4" />,
                onSelect: onAddTransform,
              },
            ]
          : []),
      ]}
    />
  );
}
