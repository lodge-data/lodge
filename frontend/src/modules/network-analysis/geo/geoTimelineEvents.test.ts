import { describe, expect, it } from "vitest";

import {
  imageryTimelineEvents,
  lifecycleTimelineEvents,
  operationTimelineEvents,
  trackTimelineEvents,
} from "./geoTimelineEvents";

describe("geo timeline events", () => {
  it("turns lifecycle transitions into selectable state events", () => {
    const events = lifecycleTimelineEvents("entity-1", {
      entity: { id: "entity-1", entity_type: "vehicle", canonical_name: "Truck" },
      now: null,
      next: [],
      pending: [],
      history: {
        has_more: false,
        transitions: [{
          from_state: "in_transit",
          from_state_display_name: "In transit",
          to_state: "staged",
          to_state_display_name: "Staged",
          entered_at: "2026-08-12T10:00:00Z",
          actor_kind: "operation",
          actor_id: null,
          operation_run_id: "run-1",
        }],
      },
      operation_history: { events: [], has_more: false },
    });
    expect(events).toEqual([expect.objectContaining({
      id: "state:run-1:2026-08-12T10:00:00Z",
      lane: "state",
      entityId: "entity-1",
      label: "Staged",
      detail: "In transit to Staged",
    })]);
  });

  it("retains every observed fix and its exact coordinates", () => {
    const events = trackTimelineEvents("entity-1", [{
      entity_id: "entity-1",
      entity_name: "Bus 12",
      entity_type: "bus",
      status: "ok",
      granularity: "raw",
      point_count: 2,
      point_budget: 100,
      suggested_granularity: null,
      segments: [{
        datatable_id: "table-1",
        identity_filter_key: "bus-12",
        out_of_range_points: 0,
        points: [
          ["2026-08-12T10:00:00Z", -87.62, 41.88],
          ["2026-08-12T10:01:00Z", -87.61, 41.89],
        ],
        paths: [],
      }],
    }]);
    expect(events).toHaveLength(2);
    expect(events[1]?.location).toEqual({ longitude: -87.61, latitude: 41.89 });
  });

  it("labels media provenance and operation failures", () => {
    const imagery = imageryTimelineEvents("entity-1", [{
      id: "file-1",
      name: "Yard camera",
      url: "/file-1",
      metadata: {
        caption: "Dock cleared",
        captured_at: "2026-08-12T11:00:00Z",
        source_label: "Camera 4",
        source_class: "observed",
        longitude: -87.6,
        latitude: 41.8,
      },
    }]);
    const operations = operationTimelineEvents("entity-1", [{
      id: "event-1",
      operation_run_id: "run-1",
      operation_display_name: "Dispatch team",
      kind: "failed",
      payload: { error: "Webhook unavailable" },
      created_at: "2026-08-12T12:01:00Z",
    }]);
    expect(imagery[0]).toMatchObject({
      label: "Dock cleared",
      detail: "Camera 4 · observed",
      media: { id: "file-1" },
    });
    expect(operations[0]).toMatchObject({
      tone: "critical",
      label: "Dispatch team: failed",
      detail: "Webhook unavailable",
    });
  });
});
