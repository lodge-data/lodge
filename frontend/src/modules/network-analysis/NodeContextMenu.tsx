import { useSurfaceActive } from "@/components/ui/surface-activity";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import type { NeighborCounts } from "./types";
import { useI18n } from "@/lib/i18n";

interface ContextMenuAction {
  label: string;
  onClick: () => void;
  divider?: boolean;
}

interface NodeContextMenuProps {
  x: number;
  y: number;
  nodeId: string;
  nodeLabel: string;
  nodeType: string;
  projectId: string;
  actions: ContextMenuAction[];
  showGraphActions?: boolean;
  onExpandByRelType: (entityId: string, relType: string) => void;
  onClose: () => void;
}

export function NodeContextMenu({
  x,
  y,
  nodeId,
  nodeLabel,
  nodeType,
  projectId,
  actions,
  showGraphActions = true,
  onExpandByRelType,
  onClose,
}: NodeContextMenuProps) {
  const surfaceActive = useSurfaceActive();
  const { t: i18nT } = useI18n();
  const menuRef = useRef<HTMLDivElement>(null);
  const [neighbors, setNeighbors] = useState<NeighborCounts | null>(null);
  const [showSearchAround, setShowSearchAround] = useState(false);

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", handleClick);
    document.addEventListener("keydown", handleEsc);
    return () => {
      document.removeEventListener("mousedown", handleClick);
      document.removeEventListener("keydown", handleEsc);
    };
  }, [onClose]);

  const handleSearchAround = async () => {
    if (neighbors) {
      setShowSearchAround(!showSearchAround);
      return;
    }
    try {
      const data = await apiFetch<NeighborCounts>(
        `/network/neighbors/${nodeId}?project_id=${projectId}`,
      );
      setNeighbors(data);
      setShowSearchAround(true);
    } catch {
      setNeighbors({ relationship_types: {}, total: 0 });
      setShowSearchAround(true);
    }
  };

  if (!surfaceActive) return null;
  return (
    <div
      ref={menuRef}
      className="fixed z-[70] min-w-52 rounded border border-border bg-popover py-1 shadow-lg"
      style={{ left: 0, top: 0, transform: `translate(${x}px, ${y}px)` }}
    >
      {/* Header */}
      <div className="border-b border-border px-3 py-1.5">
        <div className="text-xs font-medium text-foreground">{nodeLabel}</div>
        <div className="text-caption capitalize text-muted-foreground">
          {nodeType}
        </div>
      </div>

      {/* Search Around */}
      {showGraphActions ? (
        <button
          onClick={handleSearchAround}
          className="flex w-full items-center justify-between px-3 py-1.5 text-left text-xs hover:bg-surface-hover"
        >
          <span>{i18nT("Search around")}</span>
          <span className="text-muted-foreground">
            {neighbors
              ? i18nT("{value0} connections", { value0: neighbors.total })
              : "..."}
          </span>
        </button>
      ) : null}

      {showGraphActions && showSearchAround && neighbors && (
        <div className="border-t border-border bg-muted/30 py-1">
          {Object.keys(neighbors.relationship_types).length === 0 ? (
            <div className="px-3 py-1 text-caption text-muted-foreground">
              {i18nT("No connections")}
            </div>
          ) : (
            Object.entries(neighbors.relationship_types).map(
              ([relType, count]) => (
                <button
                  key={relType}
                  onClick={() => {
                    onExpandByRelType(nodeId, relType);
                    onClose();
                  }}
                  className="flex w-full items-center justify-between px-4 py-1 text-left text-caption hover:bg-surface-hover"
                >
                  <span>{relType.replace(/_/g, " ")}</span>
                  <span className="text-muted-foreground">{count}</span>
                </button>
              ),
            )
          )}
        </div>
      )}

      {/* Standard actions */}
      {actions.map((action) => (
        <div key={action.label}>
          {action.divider && <div className="my-1 border-t border-border" />}
          <button
            onClick={() => {
              action.onClick();
              onClose();
            }}
            className="flex w-full items-center px-3 py-1.5 text-left text-xs hover:bg-surface-hover"
          >
            {action.label}
          </button>
        </div>
      ))}
    </div>
  );
}
