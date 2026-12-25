import { IconAlertTriangle } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

/**
 * Last-resort overlay shown when the GPU (deck.gl) canvas cannot get a WebGL
 * context and the canvas-2d fallback also could not take over. The graph
 * normally degrades to the canvas-2d force renderer when WebGL is off, so this
 * only appears when even that is unavailable (e.g. WebGL was lost after the GPU
 * canvas had already mounted). Explains how to re-enable hardware acceleration
 * and offers a Retry that re-probes WebGL and re-initializes the GPU canvas
 * without a full reload.
 */
export function NetworkWebglUnavailable({ onRetry }: { onRetry: () => void }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-4 bg-[#09090b] px-6 text-center">
      <IconAlertTriangle className="h-7 w-7 text-muted-foreground opacity-70" />
      <div className="space-y-1">
        <div className="text-sm font-medium text-foreground">
          {i18nT("This graph needs WebGL")}
        </div>
        <div className="max-w-md text-xs text-muted-foreground">
          {i18nT(
            "Your browser has hardware acceleration (WebGL) turned off, so the network graph can&apos;t render. Turn it back on, then press Retry.",
          )}
        </div>
      </div>
      <ol className="max-w-md space-y-1.5 text-left text-xs text-muted-foreground">
        <li>
          {i18nRich(
            "1. Open <tag0> {value0} </tag0>, enable &ldquo;Use hardware acceleration when available&rdquo;, then Relaunch.",
            {
              value0: i18nT("chrome://settings/system"),
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1 py-0.5 text-foreground">
                  {chunks}
                </code>
              ),
            },
          )}
        </li>
        <li>
          {i18nRich(
            "2. Still blank? Open <tag0> {value0} </tag0> to check WebGL status.",
            {
              value0: i18nT("chrome://gpu"),
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1 py-0.5 text-foreground">
                  {chunks}
                </code>
              ),
            },
          )}
        </li>
        <li>
          {i18nRich(
            "3. Or open <tag0> {value0} </tag0>, set &ldquo;Override software rendering list&rdquo; to Enabled, then Relaunch.",
            {
              value0: i18nT("chrome://flags"),
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1 py-0.5 text-foreground">
                  {chunks}
                </code>
              ),
            },
          )}
        </li>
      </ol>
      <Button variant="outline" size="sm" onClick={onRetry}>
        {i18nT("Retry")}
      </Button>
    </div>
  );
}
