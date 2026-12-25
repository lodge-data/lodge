import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { CanvasHue } from "@/modules/canvas";
import { CANVAS_HUES } from "@/modules/canvas";
import type { AssetKind } from "@/modules/workspace/api";

const HUES: ReadonlySet<string> = new Set<string>(CANVAS_HUES);

/**
 * The canvas hue for an asset kind.
 *
 * Asset kinds already carry a colour in `assetKindMeta.accentTextClass` (the
 * kind chips in filter bars use it), and reading it here keeps a datatable the
 * same colour on the lineage canvas as it is everywhere else rather than
 * minting a second per-kind palette that would drift.
 *
 * The class is a Tailwind token of the form `text-<hue>-<weight>`, so the hue
 * is the middle segment. A kind whose accent is not one of our hues -- today
 * `text-muted-foreground` on the fallback entry -- returns null and the node
 * falls back to the neutral rail.
 */
export function assetKindHue(kind: AssetKind): CanvasHue | null {
  const match = /^text-([a-z]+)-\d+$/.exec(getAssetKindMeta(kind).accentTextClass);
  const hue = match?.[1];
  return hue && HUES.has(hue) ? (hue as CanvasHue) : null;
}
