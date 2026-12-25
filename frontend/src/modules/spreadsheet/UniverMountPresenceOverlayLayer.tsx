import { colorWithAlpha } from "./spreadsheetPrimitiveUtils";
import type { SpreadsheetPresenceOverlay } from "./presenceOverlay";
import { useI18n } from "@/lib/i18n";

export interface UniverMountPresenceOverlayLayerProps {
  presenceOverlays: SpreadsheetPresenceOverlay[];
}

/**
 * Renders per-peer selection/editing overlays over the Univer canvas.
 * Extracted verbatim from ``UniverMount``'s render.
 */
export function UniverMountPresenceOverlayLayer({
  presenceOverlays,
}: UniverMountPresenceOverlayLayerProps) {
  const { t: i18nT } = useI18n();
  if (presenceOverlays.length === 0) return null;
  return (
    <div
      className="pointer-events-none absolute inset-0 z-[8] overflow-hidden"
      data-testid="spreadsheet-presence-overlays"
    >
      {presenceOverlays.map((overlay) => (
        <div
          key={overlay.clientId}
          className="absolute box-border rounded-[3px] border-2"
          data-testid="spreadsheet-presence-overlay"
          data-presence-activity={overlay.activity?.kind ?? "selection"}
          style={{
            borderColor: overlay.color,
            backgroundColor: colorWithAlpha(overlay.color, 0.12),
            boxShadow: `0 0 0 1px ${colorWithAlpha(overlay.color, 0.22)}`,
            left: overlay.left,
            top: overlay.top,
            width: overlay.width,
            height: overlay.height,
          }}
          title={i18nT(overlay.label)}
        >
          <span
            className="absolute left-0 top-0 max-w-40 -translate-y-full truncate rounded-t-[3px] px-1.5 py-0.5 text-caption font-medium leading-4 text-white"
            style={{ backgroundColor: overlay.color }}
          >
            {overlay.activity
              ? i18nT("{value0} editing", { value0: overlay.name })
              : overlay.name}
          </span>
        </div>
      ))}
    </div>
  );
}

export default UniverMountPresenceOverlayLayer;
