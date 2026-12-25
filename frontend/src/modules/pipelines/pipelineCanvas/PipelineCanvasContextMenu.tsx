import {
  IconPlayerPlay,
  IconPlus,
  IconSettings,
  IconTrash,
} from "@tabler/icons-react";
import { type ReactNode } from "react";

import { cn } from "@/lib/utils";

import type {
  ManagedPipelineNodeRead,
  ManagedPipelineTriggerRead,
} from "../api";
import type { CanvasMenu, PipelineCanvasMenuAction } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function PipelineCanvasContextMenu({
  menu,
  createActions,
  onEdit,
  onEditTrigger,
  onAddStartCondition,
  onDelete,
  onRun,
  onDeleteEdge,
  onClose,
}: {
  menu: CanvasMenu;
  createActions: PipelineCanvasMenuAction[];
  onEdit: (node: ManagedPipelineNodeRead) => void;
  onEditTrigger?: (trigger: ManagedPipelineTriggerRead) => void;
  onAddStartCondition?: () => void;
  onDelete?: (node: ManagedPipelineNodeRead) => void;
  onRun?: (node: ManagedPipelineNodeRead) => void;
  onDeleteEdge?: (sourceNodeKey: string, targetNodeKey: string) => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const maxX = typeof window === "undefined" ? menu.x : window.innerWidth - 230;
  const maxY =
    typeof window === "undefined" ? menu.y : window.innerHeight - 180;
  const style = {
    left: Math.max(8, Math.min(menu.x, maxX)),
    top: Math.max(8, Math.min(menu.y, maxY)),
    maxHeight:
      typeof window === "undefined"
        ? undefined
        : window.innerHeight - Math.max(8, Math.min(menu.y, maxY)) - 8,
  };
  return (
    <div
      className="fixed z-50 min-w-[210px] overflow-y-auto rounded-md border border-border bg-popover p-1 text-sm text-popover-foreground shadow-lg"
      style={style}
      role="menu"
      onContextMenu={(event) => event.preventDefault()}
    >
      {menu.kind === "node" ? (
        <>
          <MenuButton
            icon={<IconPlayerPlay className="h-4 w-4" />}
            label={defineSourceText("Run this step")}
            disabled={!onRun || !menu.node.enabled}
            onClick={() => onRun?.(menu.node)}
          />
          <MenuButton
            icon={<IconSettings className="h-4 w-4" />}
            label={defineSourceText("Edit settings")}
            onClick={() => onEdit(menu.node)}
          />
          <MenuButton
            icon={<IconTrash className="h-4 w-4" />}
            label={defineSourceText("Delete step")}
            destructive
            disabled={!onDelete}
            onClick={() => onDelete?.(menu.node)}
          />
        </>
      ) : menu.kind === "trigger" ? (
        <>
          <MenuButton
            icon={<IconSettings className="h-4 w-4" />}
            label={defineSourceText("Edit start condition")}
            disabled={!onEditTrigger}
            onClick={() => onEditTrigger?.(menu.trigger)}
          />
          <MenuButton
            icon={<IconPlus className="h-4 w-4" />}
            label={defineSourceText("Add start condition")}
            disabled={!onAddStartCondition}
            onClick={() => onAddStartCondition?.()}
          />
        </>
      ) : menu.kind === "edge" ? (
        <MenuButton
          icon={<IconTrash className="h-4 w-4" />}
          label={defineSourceText("Delete edge")}
          destructive
          disabled={!onDeleteEdge}
          onClick={() => onDeleteEdge?.(menu.source, menu.target)}
        />
      ) : createActions.length > 0 ? (
        createActions.map((action) => (
          <MenuButton
            key={action.label}
            icon={action.icon ?? <IconPlus className="h-4 w-4" />}
            label={action.label}
            disabled={action.disabled}
            onClick={() => {
              onClose();
              action.onSelect(menu.position);
            }}
          />
        ))
      ) : (
        <div className="px-2 py-1.5 text-xs text-muted-foreground">
          {i18nT("No node types available.")}
        </div>
      )}
    </div>
  );
}

function MenuButton({
  icon,
  label,
  destructive = false,
  disabled = false,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  destructive?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm disabled:pointer-events-none disabled:opacity-50",
        destructive
          ? "text-destructive hover:bg-destructive/10"
          : "hover:bg-muted",
      )}
    >
      {icon}
      <span>{label}</span>
    </button>
  );
}
