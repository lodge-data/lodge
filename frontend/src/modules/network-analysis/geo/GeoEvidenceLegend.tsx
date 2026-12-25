import { formatCount } from "./geoPlacementSummary";
import type { GeoEvidenceLegendEntry } from "./geoEvidence";
import { useI18n } from "@/lib/i18n";

export interface GeoEvidenceLegendProps {
  entries: readonly GeoEvidenceLegendEntry[];
}

function swatchStyle(color: readonly [number, number, number, number]) {
  return { backgroundColor: `rgba(${color[0]}, ${color[1]}, ${color[2]}, 1)` };
}

/**
 * Key for the link encoding. Names the SHAPE as well as the colour, because
 * the shape is the carrier: a bowed arc is a model's guess and a straight one
 * is backed by a source document, and an analyst who reads those the wrong way
 * round has drawn a conclusion the data does not support.
 */
export function GeoEvidenceLegend({ entries }: GeoEvidenceLegendProps) {
  const { t: i18nT } = useI18n();
  if (entries.length === 0) return null;
  return (
    <div
      data-testid="geo-evidence-legend"
      className="pointer-events-auto w-full rounded-md border border-border/60 bg-background/85 p-2 shadow-sm backdrop-blur"
    >
      <div className="mb-1.5 text-caption text-muted-foreground">
        {i18nT("Relationship evidence")}
      </div>
      {/* Two lines, not one row: the legend lives in the shared rail, which an
       *  operator is free to narrow, and a class name truncated to "So…"
       *  teaches nothing about the encoding it exists to teach. */}
      <ul className="space-y-1.5">
        {entries.map((entry) => (
          <li key={entry.id} className="text-caption">
            <div className="flex items-center gap-1.5">
              <span
                aria-hidden
                className="h-0.5 w-4 shrink-0 rounded-full"
                style={swatchStyle(entry.color)}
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
