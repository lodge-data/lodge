import {
  IconCursorText,
  IconEdit,
  IconArrowBackUp,
  IconArrowForwardUp,
  IconLine,
  IconMapPin,
  IconHierarchy2,
  IconRoute,
  IconPolygon,
  IconPointer,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { GeoAnnotation } from "./annotations/types";
import {
  type DrawingMode,
  type DrawnPolygon,
  type GeoRegionTone,
} from "./drawing/types";
import { AnnotationEditor, RegionEditor, ToolButton } from "./GeoMarkupEditors";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface DrawingMarkupControls {
  mode: DrawingMode;
  onModeChange: (mode: DrawingMode) => void;
  zones: DrawnPolygon[];
  editingZoneId: string | null;
  onEditZone: (id: string | null) => void;
  onRenameZone: (id: string, name: string) => void;
  onToggleZone: (id: string) => void;
  onSetZoneTone: (id: string, tone: GeoRegionTone) => void;
  onDeleteZone: (id: string) => void;
  onSelectRegion?: (zone: DrawnPolygon) => void;
  pendingZoneId?: string | null;
  draftVertexCount: number;
  draftInvalid: boolean;
  canDraw: boolean;
  error: string | null;
  onDismissError: () => void;
}

export interface AnnotationMarkupControls {
  mode: "pan" | "point" | "line" | "text";
  onModeChange: (mode: "pan" | "point" | "line" | "text") => void;
  annotations: GeoAnnotation[];
  draftLength: number;
  onFinishLine: () => void;
  onCancel: () => void;
  onSelect: (annotation: GeoAnnotation) => void;
  onClearSelection: () => void;
  selectedId: string | null;
  onUpdate: (
    id: string,
    patch: Pick<GeoAnnotation, "label" | "description" | "tone">,
  ) => void;
  onAddComment: (id: string, body: string) => void;
  onRemove: (id: string) => void;
}

/** A layer the operator can show or hide from the toolbar. */
export interface VisibilityToggle {
  visible: boolean;
  onToggle: () => void;
}

interface GeoMarkupToolbarProps {
  drawing: DrawingMarkupControls;
  annotation: AnnotationMarkupControls;
  history?: {
    canUndo: boolean;
    canRedo: boolean;
    onUndo: () => void;
    onRedo: () => void;
  };
  relationships: VisibilityToggle;
  /** Movement trails between a person's dated places. */
  trails: VisibilityToggle;
}

type MarkupMode = "select" | "point" | "line" | "region" | "text" | "edit";

/** One direct-manipulation palette for every analyst-authored map object. */
export function GeoMarkupToolbar({
  drawing,
  annotation,
  history,
  relationships,
  trails,
}: GeoMarkupToolbarProps) {
  const { t: i18nT } = useI18n();
  const mode: MarkupMode =
    drawing.mode === "draw"
      ? "region"
      : drawing.mode === "edit"
        ? "edit"
        : annotation.mode === "pan"
          ? "select"
          : annotation.mode;

  const setMode = (next: MarkupMode) => {
    if (next === "region" || next === "edit") {
      annotation.onModeChange("pan");
      drawing.onModeChange(next === "region" ? "draw" : "edit");
      return;
    }
    drawing.onModeChange("pan");
    drawing.onEditZone(null);
    if (next === "select") annotation.onClearSelection();
    annotation.onModeChange(next === "select" ? "pan" : next);
  };

  const instruction =
    mode === "region"
      ? `${drawing.draftVertexCount ? `${drawing.draftVertexCount} corners · ` : ""}Click corners; click the first or press Enter to close.`
      : mode === "line"
        ? `${annotation.draftLength ? `${annotation.draftLength} points · ` : ""}Click along the route, then finish.`
        : mode === "edit"
          ? "Select a region, then drag its corners."
          : mode === "point" || mode === "text"
            ? "Click the map to place it."
            : null;

  return (
    <div
      className="relative flex items-center"
      data-testid="geo-markup-toolbar"
    >
      <div className="flex shrink-0 items-center gap-0.5 p-1">
        {(
          [
            ["select", IconPointer, i18nT("Pan and select map objects")],
            ["point", IconMapPin, i18nT("Place point")],
            ["line", IconLine, i18nT("Draw line")],
            ["region", IconPolygon, i18nT("Draw region")],
            ["text", IconCursorText, i18nT("Place text")],
            ["edit", IconEdit, i18nT("Edit region corners")],
          ] as const
        ).map(([value, Icon, label]) => (
          <Tooltip key={value}>
            <TooltipTrigger asChild>
              <Button
                type="button"
                size="icon-xs"
                variant={mode === value ? "default" : "ghost"}
                aria-label={label}
                disabled={
                  (value === "region" &&
                    !drawing.canDraw &&
                    mode !== "region") ||
                  (value === "edit" && drawing.zones.length === 0)
                }
                onClick={() => setMode(value)}
              >
                <Icon className="size-3.5" />
              </Button>
            </TooltipTrigger>
            <TooltipContent side="bottom">{label}</TooltipContent>
          </Tooltip>
        ))}
        <div className="mx-1 h-4 w-px bg-border" />
        <ToolButton
          label={defineSourceText("Undo map edit")}
          disabled={!history?.canUndo}
          onClick={() => history?.onUndo()}
        >
          <IconArrowBackUp className="size-3.5" />
        </ToolButton>
        <ToolButton
          label={defineSourceText("Redo map edit")}
          disabled={!history?.canRedo}
          onClick={() => history?.onRedo()}
        >
          <IconArrowForwardUp className="size-3.5" />
        </ToolButton>
        <div className="mx-1 h-4 w-px bg-border" />
        <ToolButton
          label={
            relationships.visible ? defineSourceText("Hide relationships") : defineSourceText("Show relationships")
          }
          pressed={relationships.visible}
          onClick={relationships.onToggle}
        >
          <IconHierarchy2 className="size-3.5" />
        </ToolButton>
        <ToolButton
          label={trails.visible ? defineSourceText("Hide movement") : defineSourceText("Show movement")}
          pressed={trails.visible}
          onClick={trails.onToggle}
        >
          <IconRoute className="size-3.5" />
        </ToolButton>
      </div>

      {instruction ? (
        <div
          className={`absolute left-0 top-full z-50 mt-1 flex w-80 items-center gap-2 rounded border border-border bg-card px-2 py-1 text-caption shadow-lg ${drawing.draftInvalid ? "text-destructive" : "text-muted-foreground"}`}
        >
          <span className="min-w-0 flex-1">{instruction}</span>
          {mode === "line" ? (
            <>
              <button
                type="button"
                onClick={annotation.onCancel}
                className="hover:text-foreground"
              >
                {i18nT("Cancel")}
              </button>
              <button
                type="button"
                disabled={annotation.draftLength < 2}
                onClick={annotation.onFinishLine}
                className="font-medium text-primary disabled:opacity-40"
              >
                {i18nT("Finish")}
              </button>
            </>
          ) : null}
        </div>
      ) : null}

      {drawing.error ? (
        <div
          className="absolute left-0 top-full z-50 mt-1 flex w-80 items-center gap-2 rounded border border-destructive/40 bg-card px-2 py-1 text-caption text-destructive shadow-lg"
          role="alert"
        >
          <span className="min-w-0 flex-1">{drawing.error}</span>
          <button
            type="button"
            onClick={drawing.onDismissError}
            className="font-medium"
          >
            {i18nT("Dismiss")}
          </button>
        </div>
      ) : null}

      {annotation.selectedId ? (
        <AnnotationEditor
          key={annotation.selectedId}
          annotation={
            annotation.annotations.find(
              (mark) => mark.id === annotation.selectedId,
            ) ?? null
          }
          onUpdate={annotation.onUpdate}
          onAddComment={annotation.onAddComment}
          onRemove={annotation.onRemove}
        />
      ) : drawing.editingZoneId ? (
        <RegionEditor
          key={drawing.editingZoneId}
          zone={
            drawing.zones.find((zone) => zone.id === drawing.editingZoneId) ??
            null
          }
          drawing={drawing}
        />
      ) : null}
    </div>
  );
}
