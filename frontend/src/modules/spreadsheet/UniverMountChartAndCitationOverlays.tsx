import { IconX } from "@tabler/icons-react";
import { SpreadsheetChartOverlayView } from "./SpreadsheetChartOverlayView";
import type { SpreadsheetChartOverlay } from "./spreadsheetChartOverlays";
import type { SpreadsheetRangeOverlay } from "./presenceOverlay";
import { useI18n } from "@/lib/i18n";

export interface UniverMountChartAndCitationOverlaysProps {
  chartOverlays: SpreadsheetChartOverlay[];
  citationFocusOverlays: SpreadsheetRangeOverlay[];
  readOnly: boolean;
  dismissCitationFocus: () => void;
}

/**
 * Chart overlays plus the citation-focus highlight + dismiss banner.
 * Extracted verbatim from ``UniverMount``'s render.
 */
export function UniverMountChartAndCitationOverlays({
  chartOverlays,
  citationFocusOverlays,
  readOnly,
  dismissCitationFocus,
}: UniverMountChartAndCitationOverlaysProps) {
  const { t: i18nT } = useI18n();
  return (
    <>
      {chartOverlays.length > 0 ? (
        <div
          className="pointer-events-none absolute inset-0 z-[7] overflow-hidden"
          data-testid="spreadsheet-chart-overlays"
        >
          {chartOverlays.map((overlay) => (
            <SpreadsheetChartOverlayView key={overlay.id} overlay={overlay} />
          ))}
        </div>
      ) : null}
      {citationFocusOverlays.length > 0 ? (
        <>
          <div
            className="pointer-events-none absolute inset-0 z-[9] overflow-hidden"
            data-testid="spreadsheet-citation-overlays"
          >
            {citationFocusOverlays.map((overlay) => (
              <div
                key={overlay.id}
                className="absolute box-border rounded-[4px] selection-marquee"
                data-testid="spreadsheet-citation-highlight"
                style={{
                  left: overlay.left,
                  top: overlay.top,
                  width: overlay.width,
                  height: overlay.height,
                  boxShadow:
                    "0 0 0 3px color-mix(in oklch, var(--primary) 25%, transparent)",
                }}
                title={overlay.title}
              >
                {!readOnly ? (
                  <span className="absolute left-0 top-0 max-w-44 -translate-y-full truncate rounded-t-[3px] bg-primary px-1.5 py-0.5 text-caption font-medium leading-4 text-primary-foreground">
                    {overlay.title ?? i18nT("Cited location")}
                  </span>
                ) : null}
              </div>
            ))}
          </div>
          {!readOnly ? (
            <div
              className="pointer-events-auto absolute right-3 top-3 z-[50] flex max-w-[min(24rem,calc(100%-1.5rem))] items-center gap-2 rounded-md border selection-glass bg-background/95 px-2.5 py-1.5 text-xs backdrop-blur-sm"
              data-testid="spreadsheet-citation-focus-banner"
            >
              <span className="min-w-0 truncate font-medium text-primary">
                {i18nT("Cited location")}
              </span>
              <button
                type="button"
                className="inline-flex h-6 shrink-0 items-center gap-1 rounded border border-border bg-background px-1.5 font-medium text-foreground hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label={i18nT("Dismiss cited location")}
                data-testid="spreadsheet-citation-focus-dismiss"
                onClick={dismissCitationFocus}
              >
                <IconX className="h-3 w-3" />
                {i18nT("Dismiss")}
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </>
  );
}

export default UniverMountChartAndCitationOverlays;
