import { createPortal } from "react-dom";
import { useState, type Dispatch, type SetStateAction } from "react";
import type { ContextMenuState } from "./compact-ontology-pane-types";
import { EntityDetailPanel } from "./EntityDetailPanel";
import { NodeContextMenu } from "./NodeContextMenu";
import type { NetworkData } from "./useNetworkData";
import { useNetworkPaneViewMode } from "./paneViewModeContext";
import { EntityActionOverlay } from "./EntityActionOverlay";
import type { GeoActionSimulation } from "./geo/geoActionSimulation";
import { projectedEntityState } from "./geo/geoActionSimulation";
import { useI18n } from "@/lib/i18n";
import { UUID_PATTERN } from "@/modules/app-workspace/appRuntimeContext";
import { useValueMenu } from "@/modules/lineage/valueSource/valueMenuContext";

interface CompactOntologyDetailPortalsProps {
  detailSlot?: HTMLElement | null;
  isActive: boolean;
  projectId: string;
  selectedNode: NetworkData["selectedNode"];
  selectedNodeLoading: boolean;
  asOfEpochSeconds: number | null;
  setLocatorSelectionKey: Dispatch<SetStateAction<string | null>>;
  setSelectedNodeId: Dispatch<SetStateAction<string | null>>;
  clearSelection: NetworkData["clearSelection"];
  handleExploreAround: (entityId: string) => Promise<void>;
  selectOrLoadNode: (nodeId: string, focusMode: "if-missing" | "never") => void;
  handleFindPath: (fromId: string) => void;
  handleShow3dData: (entityId: string) => Promise<void>;
  contextMenu: ContextMenuState | null;
  setContextMenu: Dispatch<SetStateAction<ContextMenuState | null>>;
  selectNode: NetworkData["selectNode"];
  loadGraph: NetworkData["loadGraph"];
  setHiddenNodes: Dispatch<SetStateAction<Set<string>>>;
  handleExpandByRelType: (entityId: string, relType: string) => void;
  canUseActions?: boolean;
  actionTargetEntityIds?: ReadonlyMap<string, string>;
  onPreviewAction?: (simulation: GeoActionSimulation) => void;
  actionPreview?: GeoActionSimulation | null;
}

export function CompactOntologyDetailPortals({
  detailSlot,
  isActive,
  projectId,
  selectedNode,
  selectedNodeLoading,
  asOfEpochSeconds,
  setLocatorSelectionKey,
  setSelectedNodeId,
  clearSelection,
  handleExploreAround,
  selectOrLoadNode,
  handleFindPath,
  handleShow3dData,
  contextMenu,
  setContextMenu,
  selectNode,
  loadGraph,
  setHiddenNodes,
  handleExpandByRelType,
  canUseActions = false,
  actionTargetEntityIds,
  onPreviewAction,
  actionPreview = null,
}: CompactOntologyDetailPortalsProps) {
  const { t: i18nT } = useI18n();
  const openValueMenu = useValueMenu();
  const viewMode = useNetworkPaneViewMode();
  const geographic = viewMode === "geographic";
  const actionsAvailable = geographic && canUseActions;
  const [actionsOpen, setActionsOpen] = useState(false);
  const [actionEntityId, setActionEntityId] = useState<string | null>(null);
  const [reviewedOperationId, setReviewedOperationId] = useState<string | null>(
    null,
  );
  // The entity a right-clicked node or map mark stands for, when it is one.
  const contextEntityId = contextMenu
    ? (actionTargetEntityIds?.get(contextMenu.nodeId) ?? contextMenu.nodeId)
    : null;
  const valueSourceAction =
    openValueMenu &&
    contextMenu &&
    contextEntityId &&
    UUID_PATTERN.test(contextEntityId)
      ? [
          {
            label: i18nT("Where this came from"),
            onClick: () =>
              openValueMenu(
                {
                  x: contextMenu.x,
                  y: contextMenu.y,
                  refs: [{ entityId: contextEntityId }],
                  derived: false,
                },
                { projectId },
              ),
          },
        ]
      : [];
  const selectedActionEntityId = selectedNode
    ? (actionTargetEntityIds?.get(selectedNode.id) ?? selectedNode.id)
    : null;
  const projectedState = selectedNode
    ? projectedEntityState(
        actionPreview,
        selectedNode.id,
        asOfEpochSeconds ?? 0,
      )
    : null;

  return (
    <>
      {/* Entity detail panel portal — render whenever a node is
       *  selected OR a detail fetch is in flight, so the panel can
       *  show a loading state while the API call completes. */}
      {detailSlot &&
        isActive &&
        (selectedNode || selectedNodeLoading) &&
        createPortal(
          <EntityDetailPanel
            entity={selectedNode}
            projectId={projectId}
            loading={selectedNodeLoading}
            asOfEpochSeconds={asOfEpochSeconds}
            projectedState={projectedState}
            onClose={() => {
              setLocatorSelectionKey(null);
              setSelectedNodeId(null);
              clearSelection();
            }}
            onExploreAround={handleExploreAround}
            onNavigate={(id) => selectOrLoadNode(id, "if-missing")}
            onFindPath={handleFindPath}
            canUseActions={actionsAvailable}
            actionEntityId={selectedActionEntityId}
            onPreviewAction={onPreviewAction}
            onOpenActions={
              actionsAvailable
                ? (operationId) => {
                    setActionEntityId(selectedActionEntityId);
                    setReviewedOperationId(operationId ?? null);
                    setActionsOpen(true);
                  }
                : undefined
            }
          />,
          detailSlot,
        )}

      {/* Context menu portal */}
      {contextMenu &&
        projectId &&
        createPortal(
          <NodeContextMenu
            x={contextMenu.x}
            y={contextMenu.y}
            nodeId={contextMenu.nodeId}
            nodeLabel={contextMenu.nodeLabel}
            nodeType={contextMenu.nodeType}
            projectId={projectId}
            actions={[
              ...(geographic
                ? [
                    {
                      label: i18nT("Show 3D data"),
                      onClick: () => void handleShow3dData(contextMenu.nodeId),
                    },
                    ...(actionsAvailable
                      ? [
                          {
                            label: i18nT("Review all actions"),
                            onClick: () => {
                              setActionEntityId(
                                actionTargetEntityIds?.get(
                                  contextMenu.nodeId,
                                ) ?? contextMenu.nodeId,
                              );
                              setSelectedNodeId(contextMenu.nodeId);
                              selectNode(contextMenu.nodeId);
                              setReviewedOperationId(null);
                              setActionsOpen(true);
                            },
                          },
                        ]
                      : []),
                  ]
                : [
                    {
                      label: i18nT("Explore around"),
                      onClick: () => handleExploreAround(contextMenu.nodeId),
                    },
                  ]),
              {
                label: i18nT("View details"),
                onClick: () => {
                  setSelectedNodeId(contextMenu.nodeId);
                  selectNode(contextMenu.nodeId);
                },
              },
              ...valueSourceAction,
              ...(!geographic
                ? [
                    {
                      label: i18nT('Show only "{nodeType}"', {
                        nodeType: contextMenu.nodeType,
                      }),
                      onClick: () =>
                        loadGraph({ entity_types: [contextMenu.nodeType] }),
                      divider: true,
                    },
                    {
                      label: i18nT("Hide this node"),
                      onClick: () =>
                        setHiddenNodes(
                          (prev) => new Set([...prev, contextMenu.nodeId]),
                        ),
                    },
                  ]
                : []),
            ]}
            showGraphActions={!geographic}
            onExpandByRelType={handleExpandByRelType}
            onClose={() => setContextMenu(null)}
          />,
          document.body,
        )}

      {actionsAvailable && selectedNode && projectId && actionEntityId ? (
        <EntityActionOverlay
          entity={selectedNode}
          actionEntityId={actionEntityId}
          projectId={projectId}
          reviewedOperationId={reviewedOperationId}
          open={actionsOpen}
          canUseActions={canUseActions}
          onPreviewAction={(simulation) => {
            onPreviewAction?.(simulation);
            setActionsOpen(false);
          }}
          onOpenChange={(open) => {
            setActionsOpen(open);
            if (!open) {
              setActionEntityId(null);
              setReviewedOperationId(null);
            }
          }}
        />
      ) : null}
    </>
  );
}
