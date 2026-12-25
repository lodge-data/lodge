import type { Node } from "@xyflow/react";
import type { ReactNode } from "react";

import type {
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineRunNodeRead,
  ManagedPipelineTriggerRead,
} from "../api";
import type { AdminConnector } from "../api";
import type { TransformSummary } from "@/modules/transforms/api";
import type { TestOutputPreview } from "../PipelineOutputPreviewDialog";

export const NODE_WIDTH = 320;
export const NODE_HEIGHT = 122;

export type PipelineRFNode = Node<PipelineNodeData, "pipeline">;

export interface PipelineNodeData extends Record<string, unknown> {
  projectId: string;
  node: ManagedPipelineNodeRead;
  graphNode: ManagedPipelineGraphNode | null;
  runNode: ManagedPipelineRunNodeRead | null;
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
  connectorType: string | null;
  transformOperationKind: string | null;
  inputLabels: string[];
  outputLabels: string[];
  onSelect: (node: ManagedPipelineNodeRead) => void;
  onRunNode?: (node: ManagedPipelineNodeRead) => void;
  onRunFromNode?: (node: ManagedPipelineNodeRead) => void;
  onOpenOutputPreview?: (output: TestOutputPreview) => void;
  trigger?: ManagedPipelineTriggerRead;
  /** False while the pipeline's automatic starts are paused. */
  triggersEnabled?: boolean;
  /** Connections by id, for start-condition descriptions. */
  connectorsById?: Map<string, AdminConnector>;
  onSelectTrigger?: (trigger: ManagedPipelineTriggerRead) => void;
}

export interface PipelineCanvasProps {
  projectId: string;
  orderedNodes: ManagedPipelineNodeRead[];
  triggers?: ManagedPipelineTriggerRead[];
  triggersEnabled?: boolean;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  runNodesByKey: Map<string, ManagedPipelineRunNodeRead>;
  connectorsById?: Map<string, AdminConnector>;
  nodeTypes?: ManagedPipelineNodeTypeDefinition[];
  transforms?: TransformSummary[];
  onSelect: (node: ManagedPipelineNodeRead) => void;
  onSelectTrigger?: (trigger: ManagedPipelineTriggerRead) => void;
  /** Opens a new, unsaved start condition. */
  onAddStartCondition?: () => void;
  onConnectNodes?: (sourceNodeKey: string, targetNodeKey: string) => void;
  onDisconnectNodes?: (sourceNodeKey: string, targetNodeKey: string) => void;
  onMoveNode?: (nodeKey: string, position: { x: number; y: number }) => void;
  onDeleteNode?: (node: ManagedPipelineNodeRead) => void;
  onRunNode?: (node: ManagedPipelineNodeRead) => void;
  onRunFromNode?: (node: ManagedPipelineNodeRead) => void;
  createActions?: PipelineCanvasMenuAction[];
}

export interface PipelineCanvasMenuAction {
  label: string;
  disabled?: boolean;
  icon?: ReactNode;
  onSelect: (position?: PipelineCanvasPosition | null) => void;
}

export interface PipelineCanvasPosition {
  x: number;
  y: number;
}

export type CanvasMenu =
  | {
      kind: "pane";
      x: number;
      y: number;
      position: PipelineCanvasPosition | null;
    }
  | {
      kind: "node";
      x: number;
      y: number;
      node: ManagedPipelineNodeRead;
    }
  | {
      kind: "trigger";
      x: number;
      y: number;
      trigger: ManagedPipelineTriggerRead;
    }
  | {
      kind: "edge";
      x: number;
      y: number;
      source: string;
      target: string;
    };
