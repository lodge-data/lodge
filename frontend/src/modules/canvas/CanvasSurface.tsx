import { Background, BackgroundVariant, Controls, MiniMap, type Node } from "@xyflow/react";
import type { ReactNode } from "react";

import "@xyflow/react/dist/style.css";
import "./canvas.css";

/** Fine and major rule spacing. Two layers rather than one give the sheet a
 *  sense of scale as you zoom, the way a drawing sheet does.
 *
 *  Colour is passed as a `color` prop rather than set in CSS: React Flow puts
 *  a `className` on the wrapping `<svg>`, not on the pattern path that
 *  actually carries the stroke. */
const FINE_GAP = 20;
const MAJOR_GAP = 100;

export interface CanvasSheetProps {
  /** Draw the ruled grid. Off for canvases that sit inside a dense panel. */
  grid?: boolean;
  /** Zoom / fit controls, bottom-right. */
  controls?: boolean;
  /** Minimap, bottom-left. Callers decide when a graph is big enough to need
   *  one; passing `undefined` hides it. Return a canvas tone variable so the
   *  map reads as a shrunk canvas rather than a second colour scheme. */
  minimapNodeColor?: (node: Node) => string;
  children?: ReactNode;
}

/**
 * The chrome every Lodge canvas shares: the ruled sheet, the controls, and the
 * minimap, all styled by `canvas.css`.
 *
 * Render inside `<ReactFlow>`, with `<CanvasSheet>`'s parent carrying the
 * `lodge-canvas` class from {@link canvasSurfaceClass}.
 */
export function CanvasSheet({
  grid = true,
  controls = true,
  minimapNodeColor,
  children,
}: CanvasSheetProps) {
  return (
    <>
      {grid ? (
        <>
          <Background
            id="canvas-grid-fine"
            variant={BackgroundVariant.Lines}
            gap={FINE_GAP}
            lineWidth={1}
            color="var(--canvas-rule)"
          />
          <Background
            id="canvas-grid-major"
            variant={BackgroundVariant.Lines}
            gap={MAJOR_GAP}
            lineWidth={1}
            color="var(--canvas-rule-major)"
          />
        </>
      ) : null}
      {controls ? <Controls showInteractive={false} position="bottom-right" /> : null}
      {minimapNodeColor ? (
        <MiniMap
          pannable
          zoomable
          position="bottom-left"
          nodeColor={minimapNodeColor}
          maskColor="rgba(0, 0, 0, 0.35)"
        />
      ) : null}
      {children}
    </>
  );
}
