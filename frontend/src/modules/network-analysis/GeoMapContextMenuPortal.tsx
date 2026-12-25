import { useSurfaceActive } from "@/components/ui/surface-activity";
import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import type { GeoAnnotation } from "./geo/annotations/types";
import type { DrawingMode, DrawnPolygon } from "./geo/drawing/types";
import type { GeoContextTarget } from "./geo/geoContextTarget";
import type { GeoFocusLocation } from "./geo/useGeoSearchFocus";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import { useValueMenu } from "@/modules/lineage/valueSource/valueMenuContext";

export interface GeoMapContextMenuState {
  target: GeoContextTarget;
  x: number;
  y: number;
}

interface GeoMapContextMenuPortalProps {
  state: GeoMapContextMenuState | null;
  entityLabel: (entityId: string) => string;
  setPlayhead: (epochSeconds: number) => void;
  setFocus: (focus: GeoFocusLocation) => void;
  selectEntity: (entityId: string) => void;
  setDrawingMode: (mode: DrawingMode) => void;
  editRegion: (regionId: string | null) => void;
  clearAnnotationSelection: () => void;
  inspectRegion: (region: DrawnPolygon) => void;
  toggleRegionFilter: (regionId: string) => void;
  selectAnnotation: (annotation: GeoAnnotation) => void;
  onClose: () => void;
}

/** Context commands for non-entity marks, wired to the pane's existing state. */
export function GeoMapContextMenuPortal({
  state,
  entityLabel,
  setPlayhead,
  setFocus,
  selectEntity,
  setDrawingMode,
  editRegion,
  clearAnnotationSelection,
  inspectRegion,
  toggleRegionFilter,
  selectAnnotation,
  onClose,
}: GeoMapContextMenuPortalProps) {
  const surfaceActive = useSurfaceActive();
  const { t: i18nT } = useI18n();
  const openValueMenu = useValueMenu();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!state || !surfaceActive) return;
    const dismiss = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) onClose();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [onClose, state, surfaceActive]);
  if (!state || !surfaceActive) return null;

  const target = state.target;
  // Entity targets keep using NodeContextMenu; accepting one here would mean
  // the two menus can disagree about the same ontology object.
  if (target.kind === "entity") return null;
  const title =
    target.kind === "track-fix"
      ? entityLabel(target.fix.entityId)
      : target.kind === "region"
        ? target.region.name
        : target.annotation.label;
  const kind =
    target.kind === "track-fix" ? "trajectory observation" : target.kind;
  const actions =
    target.kind === "track-fix"
      ? [
          {
            label: i18nT("Focus at this time"),
            run: () => {
              setPlayhead(target.fix.epochSeconds);
              setFocus({
                longitude: target.fix.position[0],
                latitude: target.fix.position[1],
                token: Date.now(),
              });
            },
          },
          {
            label: i18nT("View object"),
            run: () => selectEntity(target.fix.entityId),
          },
          ...(openValueMenu
            ? [
                {
                  label: i18nT("Where this came from"),
                  run: () =>
                    openValueMenu({
                      x: state.x,
                      y: state.y,
                      refs: [{ entityId: target.fix.entityId }],
                      derived: false,
                    }),
                },
              ]
            : []),
        ]
      : target.kind === "region"
        ? [
            {
              label: i18nT("Inspect region"),
              run: () => {
                setDrawingMode("edit");
                editRegion(target.region.id);
                clearAnnotationSelection();
                inspectRegion(target.region);
              },
            },
            {
              label: target.region.use_as_filter
                ? defineText("Stop filtering by region")
                : defineText("Filter to region"),
              run: () => toggleRegionFilter(target.region.id),
            },
          ]
        : [
            {
              label: i18nT("Inspect annotation"),
              run: () => selectAnnotation(target.annotation),
            },
          ];

  return createPortal(
    <div
      ref={ref}
      role="menu"
      className="fixed z-50 min-w-52 rounded border border-border bg-popover py-1 shadow-lg"
      style={{
        left: 0,
        top: 0,
        transform: `translate(${state.x}px, ${state.y}px)`,
      }}
    >
      <div className="border-b border-border px-3 py-1.5">
        <div className="max-w-64 truncate text-xs font-medium">{title}</div>
        <div className="text-caption capitalize text-muted-foreground">
          {kind}
        </div>
      </div>
      {actions.map((action) => (
        <button
          key={i18nT(action.label)}
          type="button"
          role="menuitem"
          className="block w-full px-3 py-1.5 text-left text-xs hover:bg-surface-hover"
          onClick={() => {
            action.run();
            onClose();
          }}
        >
          {i18nT(action.label)}
        </button>
      ))}
    </div>,
    document.body,
  );
}
