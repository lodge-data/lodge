import { useEffect, useRef } from "react";
import type { SpreadsheetChartOverlay } from "./spreadsheetChartOverlays";

export function SpreadsheetChartOverlayView({
  overlay,
}: {
  overlay: SpreadsheetChartOverlay;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const specSignature = JSON.stringify(overlay.spec);

  useEffect(() => {
    let cancelled = false;
    let view: { finalize?: () => void } | null = null;
    const host = hostRef.current;
    if (!host) return undefined;
    host.replaceChildren();
    const spec = JSON.parse(specSignature) as Record<string, unknown>;
    void import("vega-embed")
      .then((mod) =>
        mod.default(host, spec, {
          actions: false,
          renderer: "svg",
        }),
      )
      .then((result) => {
        if (cancelled) {
          result.view?.finalize?.();
          return;
        }
        view = result.view ?? null;
      })
      .catch((err) => {
        if (!cancelled) {
          console.warn("Spreadsheet chart render failed", err);
        }
      });
    return () => {
      cancelled = true;
      view?.finalize?.();
    };
  }, [specSignature]);

  return (
    <div
      className="absolute overflow-hidden rounded border bg-background/95 shadow-sm"
      data-testid="spreadsheet-chart-overlay"
      style={{
        left: overlay.left,
        top: overlay.top,
        width: overlay.width,
        height: overlay.height,
      }}
      title={overlay.title}
    >
      <div ref={hostRef} className="h-full w-full" />
    </div>
  );
}
