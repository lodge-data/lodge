import { formatCount } from "./geoPlacementSummary";
import type { GeoTrackLegendEntry } from "./geoTracks";
import { useI18n } from "@/lib/i18n";

export interface GeoTrackLegendProps {
  entries: readonly GeoTrackLegendEntry[];
}

/**
 * Key for the trajectory encoding. The map key reuses these same rows, so a
 * line is named in words in exactly one place.
 *
 * It names the SHAPE, not just the colour, for the same reason
 * ``GeoEvidenceLegend`` does: the shape is the carrier. A line of dots with
 * straight legs between them is a set of observed positions and says nothing
 * about the road; a solid line is geometry the SOURCE supplied. An analyst who
 * reads those the wrong way round has concluded a route from a straight hop
 * across a lake.
 *
 * Nothing on this map is ever inferred today. If a map-matched class is ever
 * added it gets its own entry here, worded so a viewer knows a routing engine
 * chose that shape, not the asset.
 */
export function GeoTrackLegend({ entries }: GeoTrackLegendProps) {
  const { t: i18nT } = useI18n();
  if (entries.length === 0) return null;
  return (
    <div
      data-testid="geo-track-legend"
      className="pointer-events-auto w-full rounded-md border border-border/60 bg-background/85 p-2 shadow-sm backdrop-blur"
    >
      <div className="mb-1.5 text-caption uppercase tracking-wide text-muted-foreground">
        {i18nT("Trajectory source")}
      </div>
      {/* Two lines per entry, not one row: the legend lives in the shared rail,
       *  which an operator is free to narrow, and a class name truncated to
       *  "Ob…" teaches nothing about the encoding it exists to teach. */}
      <ul className="space-y-1.5">
        {entries.map((entry) => (
          <li key={entry.id} className="text-caption">
            <div className="flex items-center gap-1.5">
              <span
                aria-hidden
                className="h-0.5 w-4 shrink-0 rounded-full"
                style={{
                  backgroundColor: `rgba(${entry.color[0]}, ${entry.color[1]}, ${entry.color[2]}, 1)`,
                }}
              />
              <span className="min-w-0 flex-1 truncate text-foreground/90">
                {entry.label}
              </span>
              <span className="shrink-0 tabular-nums text-muted-foreground">
                {formatCount(entry.count)}
              </span>
            </div>
            <div className="pl-[1.375rem] text-caption text-muted-foreground">
              {entry.shapeLabel}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
