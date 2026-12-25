import type { LocalizedText } from "@/lib/i18n";
import { useState } from "react";

import {
  formatCount,
  reasonsSumMatches,
  type GeoPlacementSummary,
} from "./geoPlacementSummary";
import type { GeoAlertOffMap } from "./useGeoAlerts";
import { defineText, useI18n } from "@/lib/i18n";

export interface GeoPlacementPanelProps {
  summary: GeoPlacementSummary;
  onDiagnose?: () => void;
  temporalResolved?: number;
  temporalRequested?: number;
}

/**
 * The one placement signal that never leaves the canvas.
 *
 * The full panel lives in the shared filter rail, which only the active pane
 * owns, so an inactive pane in a four-up grid would otherwise say nothing at
 * all about what it is hiding. A count an operator can read without clicking
 * is the honesty floor: the detail moves, the claim does not.
 */
export function GeoPlacementBadge({
  summary,
}: {
  summary: GeoPlacementSummary;
}) {
  const { rich: i18nRich, t: i18nT } = useI18n();
  // ``sampled`` describes the viewport that is still drawn, so while a window
  // is in flight it cannot vouch for the one being looked at. A green dot
  // beside a headline that says it is still loading is the badge claiming to
  // know something the headline just disclaimed -- and zooming OUT is exactly
  // when the answer is about to change.
  const incomplete =
    summary.pending || summary.unplaceable > 0 || summary.sampled;
  const detail =
    summary.unplaceable > 0
      ? i18nT(
          "{headline} {count, plural, one {# entity could not be placed.} other {# entities could not be placed.}}",
          { headline: summary.headline, count: summary.unplaceable },
        )
      : summary.headline;
  return (
    <div
      data-testid="geo-placement-badge"
      title={detail}
      className="pointer-events-auto flex items-center gap-1.5 rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-foreground/90 shadow-sm backdrop-blur"
    >
      <span
        aria-hidden
        className={
          incomplete
            ? "h-2 w-2 shrink-0 rounded-full bg-amber-400"
            : "h-2 w-2 shrink-0 rounded-full bg-emerald-400"
        }
      />
      {i18nRich("<tag0> {value0} of {value1} placed</tag0>", {
        value0: formatCount(summary.placed),
        value1: formatCount(summary.placeable),
        tag0: (chunks) => <span className="tabular-nums">{chunks}</span>,
      })}
    </div>
  );
}

/**
 * The pane's honesty chrome: what is drawn, what is not, and why.
 *
 * Always mounted, even in the healthy case. A count that only appears when
 * something is wrong teaches an operator to read its absence as "nothing is
 * wrong", which is exactly the inference a sampled map must not invite.
 */
export function GeoPlacementPanel({
  summary,
  onDiagnose,
  temporalResolved = 0,
  temporalRequested = 0,
}: GeoPlacementPanelProps) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const hasReasons = summary.reasons.length > 0;
  const breakdownComplete = reasonsSumMatches(summary);

  return (
    <div
      data-testid="geo-placement-panel"
      className="pointer-events-auto w-full rounded-md border border-border/60 bg-background/85 p-2 text-caption shadow-sm backdrop-blur"
    >
      <div className="flex items-start gap-1.5">
        <span
          aria-hidden
          className={
            summary.unplaceable > 0 || summary.sampled
              ? "mt-1 h-2 w-2 shrink-0 rounded-full bg-amber-400"
              : "mt-1 h-2 w-2 shrink-0 rounded-full bg-emerald-400"
          }
        />
        <div>
          <p className="text-foreground/90">
            {temporalResolved > 0
              ? i18nT(
                  "{resolved} of {requested} entities resolve from location history at this time.",
                  { resolved: temporalResolved, requested: temporalRequested },
                )
              : summary.headline}
          </p>
          {temporalResolved > 0 ? (
            <p className="mt-0.5 text-caption text-muted-foreground">
              {i18nT("Static mapping: {headline}", {
                headline: summary.headline,
              })}
            </p>
          ) : null}
        </div>
      </div>

      {summary.unplaceable > 0 ? (
        <div className="mt-1.5">
          <button
            type="button"
            onClick={() => setExpanded((open) => !open)}
            aria-expanded={expanded}
            className="w-full text-left text-caption text-amber-500 hover:text-amber-400"
          >
            {i18nT(
              "{count, plural, one {# entity could not be placed} other {# entities could not be placed}}",
              { count: summary.unplaceable },
            )}
            {summary.reasonsAvailable
              ? expanded
                ? i18nT(" (hide)")
                : i18nT(" (why)")
              : null}
          </button>
          {expanded && hasReasons ? (
            <ul className="mt-1 space-y-1">
              {summary.reasons.map((row) => (
                <li key={row.reason} className="rounded bg-muted/40 p-1.5">
                  <div className="flex items-baseline gap-1.5">
                    <span className="shrink-0 tabular-nums text-foreground">
                      {formatCount(row.count)}
                    </span>
                    <span className="text-foreground/80">{row.label}</span>
                  </div>
                  {row.fix ? (
                    <p className="mt-0.5 text-caption text-muted-foreground">
                      {row.fix}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {expanded && !summary.reasonsAvailable ? (
            <p className="mt-1 text-caption text-muted-foreground">
              {i18nT(
                "The per-viewport artifact does not carry the reason breakdown. Open the placement report for the full split.",
              )}
            </p>
          ) : null}
          {expanded && hasReasons && !breakdownComplete ? (
            <p className="mt-1 text-caption text-amber-500">
              {i18nT(
                "The breakdown does not sum to the total, so it may be incomplete.",
              )}
            </p>
          ) : null}
          {onDiagnose ? (
            <button
              type="button"
              onClick={onDiagnose}
              className="mt-1.5 rounded border border-border px-2 py-1 text-caption text-foreground hover:bg-muted"
            >
              {i18nT("Diagnose and fix")}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/** Why an off-map alert cannot be drawn, in words an operator can act on. */
const OFF_MAP_REASON_LABELS: Record<GeoAlertOffMap["reason"], LocalizedText> = {
  no_placement: defineText("no location on file"),
  unplaceable: defineText("location could not be read"),
};

/**
 * The alerts the map cannot show, and why.
 *
 * The same claim ``GeoPlacementPanel`` makes about facilities, made about
 * alerts, and deliberately built in its shape rather than as a second idiom:
 * a count, a reason, one disclosure. An operator learns the pattern once.
 *
 * The difference from the placement panel is that this one is CONDITIONAL. A
 * placement count is always shown because the absence of a warning must not be
 * read as "everything is placed"; an alerts chip that was always mounted would
 * say "0 alerts off-map" on the overwhelmingly common healthy map, which is
 * chrome spent on nothing in a rail already competing for a quarter of a cell.
 * The alerts themselves are visible as rings, so their absence is not a claim
 * this chip has to make.
 *
 * There is no withheld count and there is no "some alerts are hidden" line,
 * because the server never sends one: a count of alerts an object policy
 * withheld is a bit about hidden facilities.
 */
export function GeoOffMapAlertsPanel({
  offMap,
}: {
  offMap: readonly GeoAlertOffMap[];
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [expanded, setExpanded] = useState(false);
  if (offMap.length === 0) return null;

  const counts = new Map<GeoAlertOffMap["reason"], number>();
  for (const alert of offMap) {
    counts.set(alert.reason, (counts.get(alert.reason) ?? 0) + 1);
  }

  return (
    <div
      data-testid="geo-off-map-alerts"
      className="pointer-events-auto w-full rounded-md border border-border/60 bg-background/85 p-2 text-caption shadow-sm backdrop-blur"
    >
      <button
        type="button"
        onClick={() => setExpanded((open) => !open)}
        aria-expanded={expanded}
        className="flex w-full items-start gap-1.5 text-left text-amber-500 hover:text-amber-400"
      >
        <span
          aria-hidden
          className="mt-1 h-2 w-2 shrink-0 rounded-full bg-amber-400"
        />
        <span>
          {i18nRich("{value0} {value1} off-map {value2}", {
            value0: formatCount(offMap.length),
            value1:
              offMap.length === 1 ? i18nT("alert is") : i18nT("alerts are"),
            value2: expanded ? i18nT(" (hide)") : i18nT(" (why)"),
          })}
        </span>
      </button>
      {expanded ? (
        <ul className="mt-1 space-y-1">
          {[...counts.entries()].map(([reason, count]) => (
            <li key={reason} className="rounded bg-muted/40 p-1.5">
              <div className="flex items-baseline gap-1.5">
                <span className="shrink-0 tabular-nums text-foreground">
                  {formatCount(count)}
                </span>
                <span className="text-foreground/80">
                  {i18nT(OFF_MAP_REASON_LABELS[reason])}
                </span>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
