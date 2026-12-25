import { formatNumber } from "@/lib/format";
import { defineText, useI18n } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { cssColor } from "@lodge-labs/gpu-graph";
import { NO_VALUE_SWATCH, type ColorLegendModel } from "../colorLegendModel";
import { geoClusterFill, geoClusterRadiusPx, GEO_CLUSTER_MAX_RADIUS_PX } from "./geoClusters";
import { GEO_HEATMAP_CSS_GRADIENT } from "./geoHeatmapLayer";
import { GEO_MAP_MODES } from "./geoMapMode";
import { regionValueText, type RegionCounts, type RegionValues } from "./geoRegions";

export type GeoAggregateKey =
  | { kind: "clusters"; clusteredCount: number; singletonCount: number }
  | { kind: "heat"; pointCount: number }
  | {
      kind: "regions";
      counts: RegionCounts | null;
      /** Set when the fills are keyed to an entity property: the readings
       *  are that property's values, and the key names it and its range. */
      values?: RegionValues | null;
      /** The property the operator asked to key the fills by, while the
       *  window that carries its values is still being prepared. A key that
       *  showed entity counts in that interval was read as the answer. */
      pendingValueLabel?: string | null;
      loading: boolean;
      failed: boolean;
    };

/** Counts the cluster key demonstrates. Chosen an order of magnitude apart so
 *  the key shows the log scale doing what it does rather than three bubbles a
 *  pixel different from each other. Resolved once: their inputs are constants. */
const CLUSTER_KEY_SWATCHES = [10, 1_000, 100_000].map((count) => {
  // Scaled against the largest bubble the map can draw: an 88px swatch would
  // take the whole key, and the key is about the ordering, not the pixels.
  const scale = 22 / (GEO_CLUSTER_MAX_RADIUS_PX * 2);
  const size = `${(geoClusterRadiusPx(count) * 2 * scale).toFixed(1)}px`;
  return {
    count,
    style: { width: size, height: size, backgroundColor: cssColor(geoClusterFill(count)) },
  };
});

const REGION_KIND_TITLES: Record<RegionCounts["kind"], LocalizedText> = {
  country: defineText("Entities by country"),
  state: defineText("Entities by state or province"),
};

/** The title of a map keyed to an entity property: the property, then the
 *  boundary kind, since the reading is the property and not a count. */
const REGION_VALUE_TITLES: Record<RegionCounts["kind"], (label: string) => LocalizedText> = {
  country: (label) => defineText("{value0} by country", { value0: label }),
  state: (label) => defineText("{value0} by state or province", { value0: label }),
};

/** The node-fill key for the active colour channel. It sits in the map key
 *  because the fills it explains are on the map; a legend the operator has to
 *  find in a side panel is a legend that reads as missing. */
export function ColorKeySection({
  label,
  model,
}: {
  label: LocalizedText;
  model: ColorLegendModel;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div data-testid="geo-color-key">
      <SectionTitle>{i18nT("Colored by {value0}", { value0: i18nT(label) })}</SectionTitle>
      {model.kind === "empty" ? (
        <div className="mt-1 text-caption text-muted-foreground">
          {i18nT(model.message)}
        </div>
      ) : null}
      {model.kind === "numeric" ? (
        <div>
          <CountRamp
            gradient={model.gradient}
            low={formatNumber(model.min)}
            high={formatNumber(model.max)}
          />
          {model.noValueCount > 0 ? (
            <NoValueRow count={model.noValueCount} />
          ) : null}
        </div>
      ) : null}
      {model.kind === "categorical" ? (
        <>
          {/* Scrolls rather than truncates: an operator matching a dot color
           *  against the key needs the whole vocabulary reachable in place. */}
          <ul className="mt-1 grid max-h-56 grid-cols-1 gap-1 overflow-y-auto overscroll-contain pr-1">
            {model.rows.map((row) => (
              <li
                key={row.key}
                className="flex min-w-0 items-center gap-1.5 text-caption"
              >
                <span
                  aria-hidden
                  className="size-2.5 shrink-0 rounded-full"
                  style={{ backgroundColor: row.color }}
                />
                <span className="min-w-0 truncate text-foreground/90">
                  {i18nT(row.label)}
                </span>
                {typeof row.count === "number" ? (
                  <span className="ml-auto shrink-0 tabular-nums text-[9px] text-muted-foreground">
                    {formatNumber(row.count)}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
          {model.hiddenCount > 0 ? (
            <div className="mt-1 text-[9px] text-muted-foreground">
              {i18nT("+{value0} more values", {
                value0: model.hiddenCount,
              })}
            </div>
          ) : null}
          {model.noValueCount !== null && model.noValueCount > 0 ? (
            <NoValueRow count={model.noValueCount} />
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function NoValueRow({ count }: { count: number }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="mt-1 flex items-center gap-1.5 text-caption text-muted-foreground">
      <span
        aria-hidden
        className="size-2.5 shrink-0 rounded-full"
        style={{ backgroundColor: NO_VALUE_SWATCH }}
      />
      <span>{i18nT("No value")}</span>
      <span className="ml-auto shrink-0 tabular-nums text-[9px]">
        {formatNumber(count)}
      </span>
    </div>
  );
}

export function SectionTitle({ children }: { children: string }) {
  return (
    <div className="mt-2 border-t border-border/60 pt-1.5 text-[9px] font-semibold uppercase tracking-wide text-muted-foreground">
      {children}
    </div>
  );
}

/** Key for whichever aggregate the map is drawing: bubble sizes, the density
 *  ramp, or the region fill ramp with its readings. */
/** ``valueLabel`` names the colour property; it titles a region key whose
 *  fills are keyed to that property's values. */
export function AggregateKeySection({
  aggregate,
  valueLabel,
}: {
  aggregate: GeoAggregateKey;
  valueLabel: string | null;
}) {
  const { t: i18nT } = useI18n();
  if (aggregate.kind === "clusters") {
    return (
      <div data-testid="geo-cluster-key">
        <SectionTitle>{i18nT("Grouped entities")}</SectionTitle>
        <div className="mt-1 flex items-end justify-between gap-2">
          {CLUSTER_KEY_SWATCHES.map(({ count, style }) => (
            <div key={count} className="flex flex-col items-center gap-1">
              <span aria-hidden className="rounded-full" style={style} />
              <span className="text-[9px] tabular-nums text-muted-foreground">
                {formatNumber(count)}
              </span>
            </div>
          ))}
        </div>
        <p className="mt-1 text-caption text-foreground/90">
          {i18nT("{value0} grouped, {value1} shown individually", {
            value0: formatNumber(aggregate.clusteredCount),
            value1: formatNumber(aggregate.singletonCount),
          })}
        </p>
      </div>
    );
  }
  if (aggregate.kind === "heat") {
    return (
      <div data-testid="geo-heat-key">
        <SectionTitle>{i18nT("Entity density")}</SectionTitle>
        <CountRamp low={i18nT("Sparse")} high={i18nT("Dense")} />
        <p className="mt-1 text-caption text-foreground/90">
          {i18nT("{value0} placed entities, one count each", {
            value0: formatNumber(aggregate.pointCount),
          })}
        </p>
      </div>
    );
  }
  const { counts, loading, failed } = aggregate;
  const values = aggregate.values ?? null;
  const pending = !values && aggregate.pendingValueLabel ? aggregate.pendingValueLabel : null;
  const title = !counts
    ? GEO_MAP_MODES.regions.label
    : values && valueLabel
      ? REGION_VALUE_TITLES[counts.kind](valueLabel)
      : pending
        ? REGION_VALUE_TITLES[counts.kind](pending)
        : REGION_KIND_TITLES[counts.kind];
  return (
    <div data-testid="geo-region-key">
      <SectionTitle>{i18nT(title)}</SectionTitle>
      {failed ? (
        <p className="mt-1 text-caption text-destructive">{i18nT("Boundaries could not be loaded.")}</p>
      ) : !counts ? (
        <p className="mt-1 text-caption text-muted-foreground">
          {loading ? i18nT("Loading boundaries...") : i18nT("No placed entities to count.")}
        </p>
      ) : pending ? (
        <p className="mt-1 text-caption text-muted-foreground" data-testid="geo-region-key-preparing">
          {i18nT("Preparing the {value0} values for these regions…", { value0: pending })}
        </p>
      ) : values ? (
        <>
          <CountRamp low={regionValueText(values.min)} high={regionValueText(values.max)} />
          <p className="mt-1 text-caption text-foreground/90">
            {i18nT("{value0} regions with a value", {
              value0: formatNumber(values.values.size),
            })}
          </p>
        </>
      ) : (
        <>
          <CountRamp low="1" high={formatNumber(Math.max(1, counts.max))} />
          <p className="mt-1 text-caption text-foreground/90">
            {i18nT("{value0} entities in {value1} regions", {
              value0: formatNumber(counts.counted),
              value1: formatNumber(counts.members.size),
            })}
          </p>
          {counts.unassigned > 0 ? (
            <p className="text-caption text-muted-foreground">
              {i18nT("{value0} placed outside any boundary", {
                value0: formatNumber(counts.unassigned),
              })}
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}

/** A colour ramp with its two ends named. The density surface and the region
 *  fills run the sequential ramp; a numeric colour channel brings its own. */
function CountRamp({
  low,
  high,
  gradient = GEO_HEATMAP_CSS_GRADIENT,
}: {
  low: string;
  high: string;
  gradient?: string;
}) {
  return (
    <>
      <span
        aria-hidden
        className="mt-1 block h-1.5 w-full rounded-full"
        style={{ background: gradient }}
      />
      <div className="mt-0.5 flex justify-between text-[9px] tabular-nums text-muted-foreground">
        <span>{low}</span>
        <span>{high}</span>
      </div>
    </>
  );
}
