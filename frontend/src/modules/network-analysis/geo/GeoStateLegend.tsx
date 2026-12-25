import { formatCount } from "./geoPlacementSummary";
import {
  buildObjectStateColors,
  DWELL_RIMS,
  GEO_STATELESS_COLOR,
} from "./geoObjectStateColors";
import type { ObjectStateColors } from "./geoObjectStateColors";
import type { GeoObjectStateLegendRow } from "./useGeoObjectStates";
import { useI18n } from "@/lib/i18n";

interface GeoStateLegendProps {
  rows: readonly GeoObjectStateLegendRow[];
  /** The resolver the CANVAS built. Passed rather than rebuilt so a swatch is
   *  the drawn colour by identity rather than by coincidence -- and because
   *  this component re-renders on every camera frame, so rebuilding it would
   *  allocate a Map and a closure per row about sixty times a second through
   *  a pan. */
  colors: ObjectStateColors | null;
  /** Visible entities carrying no state at all. */
  statelessCount: number;
  loading: boolean;
  failed: boolean;
  /** The drawn set is larger than one request may ask about, so NOTHING is
   *  coloured. Said out loud rather than shown as an empty legend. */
  overBudget: boolean;
}

/**
 * What the map's colours mean when it is coloured by operational state.
 *
 * Swatches resolve through the same ``buildObjectStateColors`` the canvas
 * uses, so a swatch is literally the colour that was drawn -- never a second
 * derivation that can drift.
 *
 * The dwell key is shown alongside, because dwell is on a different channel:
 * fill answers "what state", rim answers "how long". An operator who sees a
 * thick warm ring with no key for it reads it as an error.
 */
export function GeoStateLegend({
  rows,
  colors,
  statelessCount,
  loading,
  failed,
  overBudget,
}: GeoStateLegendProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // Only when the canvas has none to give -- which is the empty case anyway.
  const resolver: ObjectStateColors = colors ?? buildObjectStateColors(rows);

  if (overBudget) {
    return (
      <div
        className="rounded-md border border-border bg-card p-2 text-caption text-amber-500"
        data-testid="geo-state-legend"
      >
        {i18nT(
          'Too many entities in view to colour by state. Zoom in and every facility in view is coloured; a partly-coloured map would read as "these have no state".',
        )}
      </div>
    );
  }

  return (
    <div
      className="rounded-md border border-border bg-card p-2"
      data-testid="geo-state-legend"
    >
      <div className="mb-1.5 text-caption uppercase tracking-wide text-muted-foreground">
        {i18nT("Operational state")}
      </div>

      {failed ? (
        <div className="text-caption text-destructive">
          {i18nT("Historical state is unavailable for this replay window.")}
        </div>
      ) : loading ? (
        <div className="text-caption text-muted-foreground">
          {i18nT("Reading state...")}
        </div>
      ) : rows.length === 0 ? (
        // Not "0 states": nothing in view has one, which is a different claim
        // from having asked and been told zero.
        <div className="text-caption text-muted-foreground">
          {i18nT("Nothing in view has an operational state yet.")}
        </div>
      ) : (
        <ul className="flex flex-col gap-0.5">
          {rows.map((row) => {
            const [r, g, b] = resolver.colorForRow(row);
            return (
              <li
                key={`${row.entity_type}:${row.state}`}
                className="flex items-center gap-1.5 text-caption"
              >
                <span
                  className="size-2.5 shrink-0 rounded-full"
                  style={{ background: `rgb(${r} ${g} ${b})` }}
                />
                <span className="min-w-0 flex-1 truncate text-foreground/90">
                  {row.display_name}
                  {row.undeclared ? (
                    // The type stopped declaring this state but objects are
                    // still sitting in it. Saying so is the difference between
                    // a legend and a guess.
                    <span className="ml-1 text-muted-foreground">
                      {i18nT("(not declared)")}
                    </span>
                  ) : null}
                </span>
                <span className="shrink-0 tabular-nums text-muted-foreground">
                  {formatCount(row.count)}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {statelessCount > 0 ? (
        <div className="mt-1.5 flex items-center gap-1.5 text-caption text-muted-foreground">
          <span
            className="size-2.5 shrink-0 rounded-full"
            style={{
              background: `rgb(${GEO_STATELESS_COLOR[0]} ${GEO_STATELESS_COLOR[1]} ${GEO_STATELESS_COLOR[2]})`,
            }}
          />
          {i18nRich("<tag0>No state · {value0}</tag0>", {
            value0: formatCount(statelessCount),
            tag0: (chunks) => <span>{chunks}</span>,
          })}
        </div>
      ) : null}

      {rows.length > 0 ? (
        <div className="mt-2 border-t border-border/60 pt-1.5">
          <div className="mb-1 text-caption uppercase tracking-wide text-muted-foreground">
            {i18nT("Time in state")}
          </div>
          <ul className="flex flex-wrap gap-x-2.5 gap-y-0.5">
            {Object.entries(DWELL_RIMS).map(([band, rim]) => (
              <li
                key={band}
                className="flex items-center gap-1 text-caption text-muted-foreground"
              >
                <span
                  className="size-2.5 shrink-0 rounded-full bg-transparent"
                  style={{
                    borderStyle: "solid",
                    borderColor: rim.color
                      ? `rgb(${rim.color[0]} ${rim.color[1]} ${rim.color[2]})`
                      : "currentColor",
                    borderWidth: `${Math.max(1, Math.round(rim.widthScale))}px`,
                  }}
                />
                {band}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
