import { NetworkTimelineScrubber } from "./NetworkTimelineScrubber";
import { GeoTemporalController } from "./geo/GeoTemporalController";
import type { GeoTemporalControllerState } from "./geo/useGeoTemporalController";
import type { NetworkTimelineState } from "./useNetworkTimeline";
import type { GeoAlert, UseGeoAlertsResult } from "./geo/useGeoAlerts";
import type { OperationalMapLiveStatus } from "./geo/useOperationalMapLive";
import type { GeoTimelineEvent } from "./geo/geoTimelineEvents";

interface NetworkGraphBottomControlsProps {
  relational: NetworkTimelineState;
  geographic: GeoTemporalControllerState;
  geographicAllTime?: {
    active: boolean;
    onChange: (active: boolean) => void;
  } | null;
  geographicView: boolean;
  incidents: UseGeoAlertsResult;
  onSelectIncident: (incident: GeoAlert) => void;
  contextEvents: readonly GeoTimelineEvent[];
  contextEventsLoading: boolean;
  contextEventsFailed: boolean;
  contextEventsIncomplete: boolean;
  onSelectContextEvent: (event: GeoTimelineEvent) => void;
  liveStatus: OperationalMapLiveStatus;
  timelineCollapsed: boolean;
  onTimelineCollapsedChange: (collapsed: boolean) => void;
}

/**
 * The pane's bottom dock.
 *
 * Only the timeline lives here now. The colour key and the colour-by control
 * moved into the pane's shared rail: the scrubber is a direct manipulation of
 * what is drawn and has to stay over the canvas, while a legend is reference
 * material that was costing a tenth of the cell it explained.
 */
export function NetworkGraphBottomControls({
  relational,
  geographic,
  geographicAllTime = null,
  geographicView,
  incidents,
  onSelectIncident,
  contextEvents,
  contextEventsLoading,
  contextEventsFailed,
  contextEventsIncomplete,
  onSelectContextEvent,
  liveStatus,
  timelineCollapsed,
  onTimelineCollapsedChange,
}: NetworkGraphBottomControlsProps) {
  const timeline =
    relational.scrubberRenderable && relational.validTimeDomain
      ? {
          domainStart: relational.validTimeDomain[0],
          domainEnd: relational.validTimeDomain[1],
          value: relational.asOfEpochSeconds,
          onChange: relational.setAsOfEpochSeconds,
          activeEdgeCount: relational.activeEdgeCount,
          totalTimedEdgeCount: relational.totalTimedEdgeCount,
        }
      : null;
  if (!geographicView && !timeline) return null;
  return (
    <div
      className={`pointer-events-none absolute ${geographicView ? "row-start-1 row-end-2 bottom-6" : "bottom-3"} left-3 z-20 flex flex-col items-start gap-2 transition-[right] duration-200 ease-out`}
      style={{ right: "calc(0.75rem + var(--network-inspector-width, 0px))" }}
    >
      <div className="flex w-full justify-center">
        {geographicView ? (
          <GeoTemporalController
            controller={geographic}
            allTime={geographicAllTime}
            incidents={incidents}
            onSelectIncident={onSelectIncident}
            contextEvents={contextEvents}
            contextEventsLoading={contextEventsLoading}
            contextEventsFailed={contextEventsFailed}
            contextEventsIncomplete={contextEventsIncomplete}
            onSelectContextEvent={onSelectContextEvent}
            liveStatus={liveStatus}
            collapsed={timelineCollapsed}
            onCollapsedChange={onTimelineCollapsedChange}
          />
        ) : timeline ? (
          <NetworkTimelineScrubber {...timeline} />
        ) : null}
      </div>
    </div>
  );
}
