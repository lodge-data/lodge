/**
 * What an embedded map tells the app beside it.
 *
 * Two claims. The state an app receives is DERIVED and BOUNDED -- the pane's
 * own state carries rows, paths and geometry that a chart never asks for and
 * that would grow without limit across a boundary that fires on every pan.
 * And the shape is defined on the HOST side: the frame proposes, the host
 * re-checks, so a frame cannot widen what an app sees.
 */
import { describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({
  apiFetch,
  apiFetchStream: vi.fn(),
  getApiEnvironmentContext: vi.fn(() => null),
}));

import {
  attachAppNetworkFrameBridge,
  workspaceFrameFetch,
} from "./appNetworkFrameBridge";
import {
  embeddedNetworkStateEquals,
  embeddedNetworkStateFrom,
  parseEmbeddedNetworkState,
  watchEmbeddedNetworkState,
} from "./appEmbeddedNetworkState";

const RAW = {
  kind: "ontology",
  loading: false,
  node_count: 124,
  edge_count: 2149,
  total_entities: 981,
  hidden_node_count: 17,
  selected_node_id: "00000000-0000-4000-8000-000000000001",
  geo_temporal: {
    startEpochSeconds: 1_757_000_000,
    endEpochSeconds: 1_757_086_400,
    playheadEpochSeconds: 1_757_040_000,
    rate: 3600,
  },
  geo_map_mode: "points",
  geo_region_level: "state",
  filters: { entity_types: ["weather_alert", "weather_zone"] },
};

describe("the state an embedded map reports", () => {
  it("keeps the vocabulary a chart asks in", () => {
    const state = embeddedNetworkStateFrom(RAW);
    expect(state).toEqual({
      selectedEntityId: "00000000-0000-4000-8000-000000000001",
      nodeCount: 124,
      edgeCount: 2149,
      totalEntities: 981,
      hiddenNodeCount: 17,
      loading: false,
      temporal: {
        startEpochSeconds: 1_757_000_000,
        endEpochSeconds: 1_757_086_400,
        playheadEpochSeconds: 1_757_040_000,
        rate: 3600,
      },
      entityTypes: ["weather_alert", "weather_zone"],
      centerEntityIds: [],
      mapMode: "points",
      regionLevel: "state",
    });
  });

  it("drops the rows, paths and geometry a chart never asks for", () => {
    const state = embeddedNetworkStateFrom({
      ...RAW,
      search_results: [{ id: "x", label: "y", entity_type: "z" }],
      highlighted_path: ["a", "b", "c"],
      geo_drawn_shapes: [{ geometry: { type: "Polygon", coordinates: [] } }],
    }) as unknown as Record<string, unknown>;
    for (const leaked of [
      "search_results",
      "highlighted_path",
      "geo_drawn_shapes",
    ]) {
      expect(leaked in state).toBe(false);
    }
  });

  it("caps a centred neighbourhood rather than naming every entity", () => {
    const many = Array.from({ length: 400 }, (_, index) => `entity-${index}`);
    const state = embeddedNetworkStateFrom({
      ...RAW,
      filters: { ...RAW.filters, center_entity_id: many },
    });
    expect(state.centerEntityIds).toHaveLength(50);
  });

  it("says no instant rather than an instant of zero in All time", () => {
    const state = embeddedNetworkStateFrom({ ...RAW, geo_temporal: null });
    expect(state.temporal).toBeNull();
    // A half-written clock is no clock: a missing playhead cannot be read as
    // the epoch, which is 1970 on every chart that plots it.
    expect(
      embeddedNetworkStateFrom({
        ...RAW,
        geo_temporal: { startEpochSeconds: 1, endEpochSeconds: 2 },
      }).temporal,
    ).toBeNull();
  });

  it("is silent while nothing moves and speaks when something does", () => {
    const first = embeddedNetworkStateFrom(RAW);
    expect(
      embeddedNetworkStateEquals(first, embeddedNetworkStateFrom(RAW)),
    ).toBe(true);
    expect(
      embeddedNetworkStateEquals(
        first,
        embeddedNetworkStateFrom({ ...RAW, hidden_node_count: 18 }),
      ),
    ).toBe(false);
  });
});

describe("the host re-checks what the frame sends", () => {
  it("delivers a well-formed pane-state message to the handler", async () => {
    const onPaneState = vi.fn();
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(channel.port1, workspaceFrameFetch("project-1"), {
      onPaneState,
    });
    channel.port2.postMessage({
      type: "pane-state",
      state: embeddedNetworkStateFrom(RAW),
    });
    await vi.waitFor(() => expect(onPaneState).toHaveBeenCalledTimes(1));
    expect(onPaneState.mock.calls[0][0].selectedEntityId).toBe(
      "00000000-0000-4000-8000-000000000001",
    );
    connection.dispose();
  });

  it("narrows a frame that tries to widen the shape", () => {
    const widened = parseEmbeddedNetworkState({
      ...embeddedNetworkStateFrom(RAW),
      secrets: "everything the pane knows",
      nodeCount: -5,
      selectedEntityId: 42,
    });
    expect(widened).not.toBeNull();
    expect("secrets" in (widened as object)).toBe(false);
    // A negative count is not a count; a non-string id is not an id.
    expect(widened?.nodeCount).toBe(0);
    expect(widened?.selectedEntityId).toBeNull();
  });

  it("drops a message that is not a state at all", () => {
    expect(parseEmbeddedNetworkState(null)).toBeNull();
    expect(parseEmbeddedNetworkState("state")).toBeNull();
  });
});

describe("when the map speaks", () => {
  it("reports once on start, then only when the answer changes", () => {
    vi.useFakeTimers();
    let raw: Record<string, unknown> = { ...RAW };
    const emit = vi.fn();
    const stop = watchEmbeddedNetworkState(() => raw, emit, 500);

    expect(emit).toHaveBeenCalledTimes(1);
    // Four ticks with nothing moving: a panel beside an idle map must not
    // rerender twice a second.
    vi.advanceTimersByTime(2000);
    expect(emit).toHaveBeenCalledTimes(1);

    raw = { ...RAW, hidden_node_count: 18 };
    vi.advanceTimersByTime(500);
    expect(emit).toHaveBeenCalledTimes(2);
    expect(emit.mock.calls[1][0].hiddenNodeCount).toBe(18);

    stop();
    raw = { ...RAW, hidden_node_count: 19 };
    vi.advanceTimersByTime(2000);
    expect(emit).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });

  it("rides out a pane that throws while it is tearing down", () => {
    vi.useFakeTimers();
    let throwing = false;
    const emit = vi.fn();
    const stop = watchEmbeddedNetworkState(
      () => {
        if (throwing) throw new Error("pane is gone");
        return { ...RAW, node_count: throwing ? 0 : 124 };
      },
      emit,
      500,
    );
    expect(emit).toHaveBeenCalledTimes(1);
    throwing = true;
    vi.advanceTimersByTime(1500);
    // Silence, not a crash and not a zero: a dropped sample leaves the last
    // true answer on screen.
    expect(emit).toHaveBeenCalledTimes(1);
    stop();
    vi.useRealTimers();
  });

  it("says nothing at all when the pane has no handle yet", () => {
    vi.useFakeTimers();
    const emit = vi.fn();
    const stop = watchEmbeddedNetworkState(() => null, emit, 500);
    vi.advanceTimersByTime(1500);
    expect(emit).not.toHaveBeenCalled();
    stop();
    vi.useRealTimers();
  });
});
