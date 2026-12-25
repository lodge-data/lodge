import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import type {
  GeoAlert,
  GeoAlertSeverity,
  UseGeoAlertsResult,
} from "./useGeoAlerts";
import type { GeoTemporalSelection } from "./geoTemporal";
import { geoIncidentEvents, positionGeoIncidents } from "./geoIncidentEvents";
import { useI18n, getActiveLocale } from "@/lib/i18n";

const MARKER_CLASS: Record<GeoAlertSeverity, string> = {
  info: "border-sky-200 bg-sky-500 hover:bg-sky-400",
  warning: "border-amber-100 bg-amber-500 hover:bg-amber-400",
  critical: "border-red-100 bg-red-500 hover:bg-red-400",
};

export function GeoIncidentLane({
  incidents,
  selection,
  onSelect,
}: {
  incidents: UseGeoAlertsResult;
  selection: GeoTemporalSelection;
  onSelect: (incident: GeoAlert) => void;
}) {
  const { t: i18nT } = useI18n();
  const events = geoIncidentEvents(incidents);
  const positioned = positionGeoIncidents(
    events,
    selection.startEpochSeconds,
    selection.endEpochSeconds,
  );
  const status = incidents.failed
    ? i18nT("Incident history unavailable")
    : incidents.loading
      ? i18nT("Reading incidents…")
      : incidents.truncated
        ? i18nT("{count}+ incidents", { count: events.length })
        : i18nT("{count, plural, one {# incident} other {# incidents}}", {
            count: events.length,
          });

  return (
    <div
      data-testid="geo-incident-lane"
      aria-label={i18nT("Incident timeline: {value0}", { value0: status })}
      className="mt-1.5 w-full"
    >
      <div className="mb-0.5 flex h-3 items-center justify-end text-[9px] tabular-nums text-muted-foreground">
        {status}
      </div>
      <div className="relative h-7 w-full overflow-hidden rounded-sm bg-muted/35">
        <div className="absolute inset-x-3 top-1/2 h-px bg-border" />
        <div className="absolute inset-x-3 inset-y-0">
          {positioned.map(({ incident, left, offsetPx }) => {
            const detectedAt = Date.parse(incident.created_at ?? "") / 1_000;
            return (
              <Tooltip key={incident.id}>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-label={i18nT("{value0} incident: {value1}", {
                      value0: incident.severity,
                      value1: incident.rule_name,
                    })}
                    onClick={() => onSelect(incident)}
                    style={{ left: `calc(${left}% + ${offsetPx}px)` }}
                    className={cn(
                      "absolute top-1 grid size-5 -translate-x-1/2 place-items-center rounded-full border-2 shadow-sm transition-transform hover:z-10 hover:scale-110 focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      MARKER_CLASS[incident.severity],
                    )}
                  >
                    <span className="size-1.5 rounded-full bg-white" />
                  </button>
                </TooltipTrigger>
                <TooltipContent side="top" className="max-w-64">
                  <div className="text-xs font-medium">
                    {incident.rule_name}
                  </div>
                  <div className="text-caption text-muted-foreground">
                    {incident.entity_name ?? i18nT("Project event")} ·{" "}
                    {incident.severity} ·{" "}
                    {new Date(detectedAt * 1_000).toLocaleString(
                      getActiveLocale(),
                    )}
                  </div>
                </TooltipContent>
              </Tooltip>
            );
          })}
        </div>
      </div>
    </div>
  );
}
