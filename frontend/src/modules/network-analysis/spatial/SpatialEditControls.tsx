import {
  IconArrowBackUp,
  IconArrowForwardUp,
  IconTrash,
} from "@tabler/icons-react";

import { HeaderIconButton } from "../HeaderIconButton";
import type { SpatialDisplayMode, SpatialEditTool } from "./spatialCanvasTypes";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function SpatialEditControls({
  hasBranch,
  hasModel,
  displayMode,
  editing,
  editTool,
  canUndo,
  canRedo,
  dirty,
  locked = false,
  onToggleEditing,
  onUndo,
  onRedo,
  onDiscard,
  onEditToolChange,
  onDisplayModeChange,
}: {
  hasBranch: boolean;
  hasModel: boolean;
  displayMode: SpatialDisplayMode | "split";
  editing: boolean;
  editTool: SpatialEditTool;
  canUndo: boolean;
  canRedo: boolean;
  dirty: boolean;
  locked?: boolean;
  onToggleEditing: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onDiscard: () => void;
  onEditToolChange: (tool: SpatialEditTool) => void;
  onDisplayModeChange: (mode: SpatialDisplayMode | "split") => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <button
        type="button"
        disabled={locked || !hasBranch || !hasModel || displayMode === "scan"}
        onClick={onToggleEditing}
        className={`h-8 rounded border px-2 text-xs ${
          editing
            ? "border-sky-400 bg-sky-500/20 text-sky-100"
            : "border-white/15 bg-zinc-950 text-zinc-100"
        }`}
        title={
          locked
            ? i18nT("Exit operation replay before editing")
            : hasBranch
              ? i18nT("Edit reconstructed entities on this branch")
              : i18nT("Switch to a project branch to edit the reconstruction")
        }
      >
        {editing ? i18nT("Editing") : i18nT("Edit")}
      </button>
      {editing ? (
        <>
          <select
            aria-label={i18nT("Spatial edit tool")}
            value={editTool}
            onChange={(event) =>
              onEditToolChange(event.target.value as SpatialEditTool)
            }
            className="h-8 rounded border border-white/15 bg-zinc-950 px-2 text-xs text-zinc-100"
          >
            <option value="translate">{i18nT("Move")}</option>
            <option value="rotate">{i18nT("Rotate")}</option>
            <option value="scale">{i18nT("Resize")}</option>
          </select>
          <HeaderIconButton
            label={defineSourceText("Undo spatial edit")}
            disabled={!canUndo}
            onClick={onUndo}
            className="size-8 border border-white/15 bg-zinc-950 text-zinc-200 hover:bg-white/10"
          >
            <IconArrowBackUp className="size-4" />
          </HeaderIconButton>
          <HeaderIconButton
            label={defineSourceText("Redo spatial edit")}
            disabled={!canRedo}
            onClick={onRedo}
            className="size-8 border border-white/15 bg-zinc-950 text-zinc-200 hover:bg-white/10"
          >
            <IconArrowForwardUp className="size-4" />
          </HeaderIconButton>
          <HeaderIconButton
            label={defineSourceText("Discard spatial draft")}
            disabled={!dirty}
            onClick={onDiscard}
            className="size-8 border border-white/15 bg-zinc-950 text-zinc-200 hover:bg-white/10"
          >
            <IconTrash className="size-4" />
          </HeaderIconButton>
        </>
      ) : null}
      <select
        aria-label={i18nT("Spatial display")}
        value={displayMode}
        onChange={(event) =>
          onDisplayModeChange(
            event.target.value as SpatialDisplayMode | "split",
          )
        }
        className="h-8 rounded border border-white/15 bg-zinc-950 px-2 text-xs text-zinc-100"
        disabled={locked || !hasModel}
      >
        <option value="scan">{i18nT("Scan")}</option>
        <option value="overlay">{i18nT("Overlay")}</option>
        <option value="reconstruction">{i18nT("Reconstructed")}</option>
        <option value="split">{i18nT("Split")}</option>
      </select>
    </>
  );
}
