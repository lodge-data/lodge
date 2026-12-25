import { createPortal } from "react-dom";

import { useI18n } from "@/lib/i18n";
import { NodeSummaryPopover } from "../NodeSummaryPopover";
import type { NodeSummaryCardOptions } from "../nodeSummaryCard";
import {
  spatialPlacementContextRows,
  type SpatialEntityPlacement,
} from "./spatialPlacements";

export interface SpatialSummaryAnchor {
  entityId: string;
  x: number;
  y: number;
}

export function SpatialPlacementSummary({
  active,
  boundaryElement,
  canOpenDetails,
  cardOptions,
  onCardLink,
  onClose,
  onNavigate,
  onOpenDetails,
  onOpenEntityPage,
  placements,
  projectId,
  summary,
}: {
  active: boolean;
  boundaryElement: HTMLElement | null;
  canOpenDetails: boolean;
  cardOptions: NodeSummaryCardOptions | null;
  onCardLink?: (action: string, entityId: string) => void;
  onClose: () => void;
  onNavigate: (entityId: string, anchor: SpatialSummaryAnchor) => void;
  onOpenDetails: (entityId: string) => void;
  onOpenEntityPage?: (entityId: string) => void;
  placements: readonly SpatialEntityPlacement[];
  projectId: string;
  summary: SpatialSummaryAnchor | null;
}) {
  const { t: i18nT } = useI18n();
  if (!summary || !active) return null;
  const placement = placements.find(
    (item) => item.entity_id === summary.entityId,
  );
  return createPortal(
    <NodeSummaryPopover
      key={`${summary.entityId}:${summary.x}:${summary.y}`}
      nodeId={summary.entityId}
      x={summary.x}
      y={summary.y}
      projectId={projectId}
      node={undefined}
      canOpenDetails={canOpenDetails}
      cardOptions={cardOptions}
      onCardLink={onCardLink}
      onOpenDetails={onOpenDetails}
      onNavigate={(entityId) => onNavigate(entityId, summary)}
      onOpenEntityPage={onOpenEntityPage}
      contextRows={
        placement
          ? spatialPlacementContextRows(placement)
          : [i18nT("Placement assurance unavailable")]
      }
      onClose={onClose}
      boundaryElement={boundaryElement}
    />,
    document.body,
  );
}
