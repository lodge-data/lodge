import { describe, expect, it } from "vitest";
import {
  boundGeoRegionForSnapshot,
  boundGeoAnnotationsForSnapshot,
  normaliseSources,
  paneStateToCommand,
  parseSnapshot,
  serialiseSnapshot,
  trimStateForSnapshot,
  SNAPSHOT_GEO_REGION_KEY,
  SNAPSHOT_GEO_REGION_MAX_VERTICES,
  SNAPSHOT_GEO_REGION_OMITTED_KEY,
} from "./NetworkWorkspace-snapshot";

function square(scale = 1): number[][] {
  return [
    [-89 * scale, 43],
    [-88 * scale, 43],
    [-88 * scale, 44],
    [-89 * scale, 44],
    [-89 * scale, 43],
  ];
}

describe("view mode through the snapshot codec", () => {
  it("preserves a geographic ontology pane", () => {
    expect(
      normaliseSources([{ kind: "ontology", view: "geographic" }]),
    ).toEqual([{ kind: "ontology", view: "geographic" }]);
  });

  it("preserves a spatial ontology pane", () => {
    expect(normaliseSources([{ kind: "ontology", view: "spatial" }])).toEqual([
      { kind: "ontology", view: "spatial" },
    ]);
  });

  it("drops an unknown view token", () => {
    expect(normaliseSources([{ kind: "ontology", view: "isometric" }])).toEqual(
      [{ kind: "ontology" }],
    );
  });

  it("does not put a view mode on a source that cannot render one", () => {
    const id = "33333333-3333-4333-8333-333333333333";
    expect(
      normaliseSources([
        { kind: "mapping", id, name: "F", view: "geographic" },
      ]),
    ).toEqual([{ kind: "mapping", id, name: "F" }]);
  });

  it("survives a serialise/parse round trip", () => {
    const snap = {
      workspace_id: null,
      graphs: [
        { kind: "ontology" as const, view: "geographic" as const },
        { kind: "ontology" as const },
      ],
      pane_states: [null, null],
      situation: null,
      situation_dismissed: false,
    };
    expect(parseSnapshot(serialiseSnapshot(snap)).graphs).toEqual(snap.graphs);
  });

  it("reads a pre-geography snapshot as relational", () => {
    expect(parseSnapshot({ graphs: [{ kind: "ontology" }] }).graphs).toEqual([
      { kind: "ontology" },
    ]);
  });
});

describe("persisted region bounding", () => {
  it("rounds coordinates to the persisted precision", () => {
    const region = boundGeoRegionForSnapshot({
      type: "Polygon",
      coordinates: [
        [
          [-89.4012345678, 43.0731111111],
          [-88.4012345678, 43.0731111111],
          [-88.4012345678, 44.0731111111],
          [-89.4012345678, 43.0731111111],
        ],
      ],
    });
    expect(region).toEqual({
      type: "Polygon",
      coordinates: [
        [
          [-89.401235, 43.073111],
          [-88.401235, 43.073111],
          [-88.401235, 44.073111],
          [-89.401235, 43.073111],
        ],
      ],
    });
  });

  it("accepts a MultiPolygon", () => {
    const region = boundGeoRegionForSnapshot({
      type: "MultiPolygon",
      coordinates: [[square()], [square(0.5)]],
    });
    expect(region?.type).toBe("MultiPolygon");
    expect((region?.coordinates as unknown[]).length).toBe(2);
  });

  it("rejects an unclosed ring", () => {
    expect(
      boundGeoRegionForSnapshot({
        type: "Polygon",
        coordinates: [square().slice(0, 4)],
      }),
    ).toBeNull();
  });

  it("rejects out-of-range and non-numeric coordinates", () => {
    expect(
      boundGeoRegionForSnapshot({
        type: "Polygon",
        coordinates: [
          [
            [-181, 43],
            [-88, 43],
            [-88, 44],
            [-181, 43],
          ],
        ],
      }),
    ).toBeNull();
    expect(
      boundGeoRegionForSnapshot({
        type: "Polygon",
        coordinates: [
          [
            ["-89", 43],
            [-88, 43],
            [-88, 44],
            ["-89", 43],
          ],
        ],
      }),
    ).toBeNull();
  });

  it("rejects a ring past the vertex budget", () => {
    const ring: number[][] = [];
    for (let i = 0; i <= SNAPSHOT_GEO_REGION_MAX_VERTICES; i += 1) {
      ring.push([-89 + i * 1e-5, 43]);
    }
    ring.push([-89, 43]);
    ring[ring.length - 1] = [ring[0][0], ring[0][1]];
    expect(
      boundGeoRegionForSnapshot({ type: "Polygon", coordinates: [ring] }),
    ).toBeNull();
  });

  it("records an omission instead of persisting an unusable region", () => {
    const trimmed = trimStateForSnapshot({
      [SNAPSHOT_GEO_REGION_KEY]: { type: "LineString", coordinates: [] },
      node_size: "connections",
    });
    expect(trimmed?.[SNAPSHOT_GEO_REGION_KEY]).toBeUndefined();
    expect(trimmed?.[SNAPSHOT_GEO_REGION_OMITTED_KEY]).toBe(true);
    expect(trimmed?.node_size).toBe("connections");
  });

  it("keeps a well-formed region and clears a stale omission flag", () => {
    const trimmed = trimStateForSnapshot({
      [SNAPSHOT_GEO_REGION_KEY]: { type: "Polygon", coordinates: [square()] },
      [SNAPSHOT_GEO_REGION_OMITTED_KEY]: true,
    });
    expect(trimmed?.[SNAPSHOT_GEO_REGION_KEY]).toBeTruthy();
    expect(trimmed?.[SNAPSHOT_GEO_REGION_OMITTED_KEY]).toBeUndefined();
  });

  it("still strips the ephemeral keys", () => {
    const trimmed = trimStateForSnapshot({
      search_results: [1, 2, 3],
      loading: true,
      color_mode: "community",
    });
    expect(trimmed).toEqual({ color_mode: "community" });
  });
});

describe("operational situation persistence", () => {
  it("preserves bounded situation fields", () => {
    const parsed = parseSnapshot({
      graphs: [{ kind: "ontology", view: "geographic" }],
      situation: {
        title: "Port disruption",
        question: "What changed?",
        summary: "Two observations conflict.",
        next_action: "Review imagery",
        status: "monitoring",
        severity: "elevated",
      },
    });
    expect(parsed.situation).toMatchObject({
      title: "Port disruption",
      status: "monitoring",
      severity: "elevated",
    });
  });

  it("rejects malformed annotation coordinates without partial geometry", () => {
    expect(
      boundGeoAnnotationsForSnapshot([
        {
          id: "bad",
          kind: "line",
          label: "Impossible",
          geometry: {
            type: "LineString",
            coordinates: [
              [-87.6, 41.8],
              [900, 41.9],
            ],
          },
        },
      ]),
    ).toEqual([]);
  });

  it("preserves bounded annotation context and presentation", () => {
    expect(
      boundGeoAnnotationsForSnapshot([
        {
          id: "note-1",
          kind: "point",
          label: "Blocked entrance",
          description: "Use the north gate.",
          tone: "red",
          geometry: { type: "Point", coordinates: [-87.6, 41.8] },
          created_at: "2026-08-12T12:00:00Z",
          author_name: "Analyst One",
          revisions: [
            {
              updated_at: "2026-08-12T12:05:00Z",
              author_name: "Analyst One",
              label: "Entrance",
              tone: "amber",
            },
          ],
          comments: [
            {
              id: "comment-1",
              body: "Verified from the camera feed.",
              author_name: "Reviewer Two",
              created_at: "2026-08-12T12:06:00Z",
            },
          ],
        },
      ]),
    ).toEqual([
      expect.objectContaining({
        description: "Use the north gate.",
        tone: "red",
        author_name: "Analyst One",
        revisions: [expect.objectContaining({ label: "Entrance" })],
        comments: [
          expect.objectContaining({ body: "Verified from the camera feed." }),
        ],
      }),
    ]);
  });
});

describe("persisted geographic replay state", () => {
  const temporal = {
    start_epoch_seconds: 1_700_000_000,
    end_epoch_seconds: 1_700_003_600,
    playhead_epoch_seconds: 1_700_001_800,
    rate: 60,
  };

  it("keeps a bounded replay window and rehydrates it as a pane command", () => {
    const trimmed = trimStateForSnapshot({ geo_temporal: temporal });
    expect(trimmed).toEqual({ geo_temporal: temporal });
    expect(paneStateToCommand(trimmed)).toEqual({ geo_temporal: temporal });
  });

  it("drops a replay window that exceeds the read bound", () => {
    const trimmed = trimStateForSnapshot({
      geo_temporal: {
        ...temporal,
        // More than the century bound behind the window's end. The bound
        // moved from a year to a century when valid-time windows arrived;
        // a year-wide window is a legitimate roster history now.
        start_epoch_seconds: -2_000_000_000,
      },
    });
    expect(trimmed).toEqual({});
    expect(paneStateToCommand({ geo_temporal: { rate: 60 } })).toBeNull();
  });
});

describe("node size replay", () => {
  it("replays node_size as saved", () => {
    expect(paneStateToCommand({ node_size: "uniform" })).toEqual({
      node_size: "uniform",
    });
    expect(paneStateToCommand({ node_size: "pagerank" })).toEqual({
      node_size: "pagerank",
    });
  });

  it("reads a legacy pagerank default as the new uniform default", () => {
    // Every pane wrote size_metric with its old pagerank default, so a legacy
    // pagerank cannot be told apart from "never chose".
    expect(paneStateToCommand({ size_metric: "pagerank" })).toEqual({
      node_size: "uniform",
    });
  });

  it("keeps an explicit legacy choice", () => {
    expect(paneStateToCommand({ size_metric: "degree" })).toEqual({
      node_size: "connections",
    });
    expect(paneStateToCommand({ size_metric: "betweenness" })).toEqual({
      node_size: "betweenness",
    });
  });

  it("lets node_size win over a stale legacy field", () => {
    expect(
      paneStateToCommand({ node_size: "uniform", size_metric: "degree" }),
    ).toEqual({ node_size: "uniform" });
  });
});

describe("persisted geographic investigation state", () => {
  it("clears selection when the snapshot records a deselected pane", () => {
    expect(paneStateToCommand({ selected_node_id: null })).toEqual({
      clear_selection: true,
    });
    // A state that never spoke about selection stays silent about it.
    expect(paneStateToCommand({ node_size: "connections" })).toEqual({
      node_size: "connections",
    });
    // A mapping pane's non-UUID selection is a selection, not a deselect:
    // it is neither restored (the UUID gate) nor destroyed.
    expect(paneStateToCommand({ selected_node_id: "row-42" })).toBeNull();
  });

  it("restores the selected entity and bounded map presentation", () => {
    const selected = "11111111-1111-4111-8111-111111111111";
    const trimmed = trimStateForSnapshot({
      selected_node_id: selected,
      geo_camera: {
        longitude: -87.62,
        latitude: 41.88,
        zoom: 12,
        pitch: 35,
        bearing: 4,
      },
      geo_timeline_collapsed: true,
      geo_map_mode: "points",
      geo_show_labels: true,
      geo_show_trails: true,
      geo_space_time_search: {
        run_id: "22222222-2222-4222-8222-222222222222",
        zone_id: "zone-1",
      },
      drawn_zones: [
        {
          id: "zone-1",
          name: "Affected area",
          use_as_filter: true,
          tone: "blue",
          geometry: {
            type: "Polygon",
            coordinates: [square()],
          },
        },
      ],
    });
    expect(trimmed?.selected_node_id).toBe(selected);
    expect(trimmed?.drawn_zones).toHaveLength(1);
    expect(trimmed?.drawn_zones).toMatchObject([{ tone: "blue" }]);
    expect(paneStateToCommand(trimmed)).toMatchObject({
      select_entity_id: selected,
      geo_timeline_collapsed: true,
      geo_map_mode: "points",
      geo_show_labels: true,
      geo_show_trails: true,
      geo_space_time_search: {
        run_id: "22222222-2222-4222-8222-222222222222",
        zone_id: "zone-1",
      },
    });
  });

  it("round-trips the all-time replay choice", () => {
    const trimmed = trimStateForSnapshot({ geo_all_time: true });
    expect(trimmed?.geo_all_time).toBe(true);
    expect(paneStateToCommand(trimmed)).toEqual({ geo_all_time: true });
  });

  it("drops malformed cameras and zones", () => {
    const trimmed = trimStateForSnapshot({
      geo_camera: { longitude: "bad" },
      drawn_zones: [
        { id: "bad", geometry: { type: "Polygon", coordinates: [] } },
      ],
    });
    expect(trimmed).toEqual({ drawn_zones: [] });
  });

  it("drops malformed saved space-time search references", () => {
    expect(
      trimStateForSnapshot({
        geo_space_time_search: { run_id: "not-a-uuid", zone_id: "zone-1" },
      }),
    ).toEqual({});
  });
});
