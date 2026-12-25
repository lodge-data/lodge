import type { GeoImageryFrame } from "./geoImageryLayer";
import type { GeoTrackResponse } from "./geoTracksApi";
import type {
  ObjectLifecycle,
  ObjectLifecycleOperationEvent,
} from "@/modules/operations/objectLifecycleApi";
import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type GeoTimelineLane = "state" | "observation" | "imagery" | "operation";

export interface GeoTimelineEvent {
  id: string;
  lane: GeoTimelineLane;
  entityId: string;
  epochSeconds: number;
  label: LocalizedText;
  detail: LocalizedText;
  location?: { longitude: number; latitude: number };
  tone?: "neutral" | "info" | "warning" | "critical" | "success";
  media?: GeoImageryFrame;
}

function instant(value: string | null | undefined): number | null {
  const milliseconds = Date.parse(value ?? "");
  return Number.isFinite(milliseconds) ? milliseconds / 1_000 : null;
}

export function lifecycleTimelineEvents(
  entityId: string,
  lifecycle: ObjectLifecycle | null,
): GeoTimelineEvent[] {
  if (!lifecycle) return [];
  return lifecycle.history.transitions.flatMap((transition, index) => {
    const epochSeconds = instant(transition.entered_at);
    if (epochSeconds === null) return [];
    return [
      {
        id: `state:${transition.operation_run_id ?? index}:${transition.entered_at}`,
        lane: "state" as const,
        entityId,
        epochSeconds,
        // The states' names from the kind's lifecycle, not their keys.
        label: transition.to_state_display_name,
        detail: transition.from_state_display_name
          ? defineSourceText("{value0} to {value1}", {
              value0: transition.from_state_display_name,
              value1: transition.to_state_display_name,
            })
          : defineSourceText("Entered {value0}", {
              value0: transition.to_state_display_name,
            }),
        tone: "info" as const,
      },
    ];
  });
}

export function trackTimelineEvents(
  entityId: string,
  tracks: readonly GeoTrackResponse[],
): GeoTimelineEvent[] {
  return tracks.flatMap((track) =>
    track.segments.flatMap((segment) =>
      segment.points.flatMap(([timestamp, longitude, latitude], index) => {
        const epochSeconds = instant(timestamp);
        if (epochSeconds === null) return [];
        return [
          {
            id: `observation:${segment.datatable_id}:${segment.identity_filter_key}:${index}:${timestamp}`,
            lane: "observation" as const,
            entityId,
            epochSeconds,
            label: defineSourceText("Position observed"),
            detail: defineSourceText("{value0} · {value1} observations", {
              value0: track.entity_name ?? track.entity_type,
              value1: track.granularity,
            }),
            location: { longitude, latitude },
            tone: "neutral" as const,
          },
        ];
      }),
    ),
  );
}

export function imageryTimelineEvents(
  entityId: string,
  frames: readonly GeoImageryFrame[],
): GeoTimelineEvent[] {
  return frames.flatMap((frame) => {
    const epochSeconds = instant(frame.metadata.captured_at);
    if (epochSeconds === null) return [];
    const longitude = frame.metadata.longitude;
    const latitude = frame.metadata.latitude;
    return [
      {
        id: `imagery:${frame.id}`,
        lane: "imagery" as const,
        entityId,
        epochSeconds,
        label: frame.metadata.caption || frame.name,
        detail: defineSourceText("{value0} · {value1}", {
          value0: frame.metadata.source_label ?? defineSourceText("Project media"),
          value1: frame.metadata.source_class ?? defineSourceText("imported"),
        }),
        location:
          Number.isFinite(longitude) && Number.isFinite(latitude)
            ? { longitude: longitude!, latitude: latitude! }
            : undefined,
        tone: "success" as const,
        media: frame,
      },
    ];
  });
}

export function operationTimelineEvents(
  entityId: string,
  events: readonly ObjectLifecycleOperationEvent[],
): GeoTimelineEvent[] {
  return events.flatMap((event) =>
    operationAuditTimelineEvent(entityId, event),
  );
}

function operationAuditTimelineEvent(
  entityId: string,
  event: ObjectLifecycleOperationEvent,
): GeoTimelineEvent[] {
  const epochSeconds = instant(event.created_at);
  if (epochSeconds === null) return [];
  const kind = event.kind.replaceAll("_", " ");
  const payloadDetail =
    typeof event.payload.error === "string"
      ? event.payload.error
      : typeof event.payload.detail === "string"
        ? event.payload.detail
        : null;
  return [
    {
      id: `operation:${event.id}`,
      lane: "operation",
      entityId,
      epochSeconds,
      label: defineSourceText("{value0}: {value1}", {
        value0: event.operation_display_name,
        value1: kind,
      }),
      detail: payloadDetail ?? kind,
      tone: operationEventTone(event.kind),
    },
  ];
}

function operationEventTone(kind: string): GeoTimelineEvent["tone"] {
  if (kind === "failed" || kind === "cancelled" || kind === "rollback")
    return "critical";
  if (kind === "succeeded" || kind === "approved") return "success";
  if (kind === "approval_requested" || kind === "revision_requested")
    return "warning";
  return "info";
}
