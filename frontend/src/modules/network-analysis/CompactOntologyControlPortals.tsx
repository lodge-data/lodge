import { createPortal } from "react-dom";
import type { ComponentProps } from "react";

import { GeoMarkupToolbar, type AnnotationMarkupControls, type DrawingMarkupControls, type VisibilityToggle } from "./geo/GeoMarkupToolbar";
import { RegionSelectPanel } from "./geo/region/RegionSelectPanel";
import { NetworkFilterPanel } from "./NetworkFilterPanel";
import { NetworkGraphLegend } from "./NetworkGraphLegend";

interface CompactOntologyControlPortalsProps {
  active: boolean;
  geographic: boolean;
  slots: {
    filter?: HTMLElement | null;
    legend?: HTMLElement | null;
    region?: HTMLElement | null;
  };
  filter: ComponentProps<typeof NetworkFilterPanel>;
  legend: ComponentProps<typeof NetworkGraphLegend>;
  onGeoChromeSlot: (node: HTMLDivElement | null) => void;
  geoHeaderSlot?: HTMLElement | null;
  region: {
    result: ComponentProps<typeof RegionSelectPanel> | null;
    drawing: DrawingMarkupControls;
  };
  annotation: AnnotationMarkupControls;
  history: {
    canUndo: boolean;
    canRedo: boolean;
    onUndo: () => void;
    onRedo: () => void;
  };
  relationships: VisibilityToggle;
  trails: VisibilityToggle;
}

/** Header-popover bodies for the ontology pane, kept out of its canvas logic. */
export function CompactOntologyControlPortals({
  active,
  geographic,
  slots,
  filter,
  legend,
  onGeoChromeSlot,
  geoHeaderSlot,
  region,
  annotation,
  history,
  relationships,
  trails,
}: CompactOntologyControlPortalsProps) {
  if (!active) return null;
  return (
    <>
      {slots.filter ? createPortal(<NetworkFilterPanel {...filter} />, slots.filter) : null}
      {slots.legend
        ? createPortal(
            <div className="p-2">
              <NetworkGraphLegend {...legend} />
            </div>,
            slots.legend,
          )
        : null}
      {geographic && slots.region
        ? createPortal(
            <div data-testid="geo-pane-chrome" className="flex flex-col gap-2 p-2">
              <div ref={onGeoChromeSlot} className="flex flex-col gap-2" />
              {region.result ? <RegionSelectPanel {...region.result} /> : null}
            </div>,
            slots.region,
          )
        : null}
      {geographic && geoHeaderSlot
        ? createPortal(
            <div className="mx-1 border-x border-border">
              <GeoMarkupToolbar drawing={region.drawing} annotation={annotation} history={history} relationships={relationships} trails={trails} />
            </div>,
            geoHeaderSlot,
          )
        : null}
    </>
  );
}
