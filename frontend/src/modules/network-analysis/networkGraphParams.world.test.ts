import { describe, expect, it } from "vitest";

import { buildGeoBinaryGraphParams } from "./networkGraphParams";
import { GEO_WORLD_BOUNDS, quantizeViewportTile } from "./networkViewportTiles";
import { DEFAULT_NETWORK_NODE_WINDOW } from "./network-window";
import type { NetworkFilters } from "./types";

// The backend prewarms exactly this artifact when it materializes a projection
// (GEO_WORLD_BBOX, GEO_WORLD_WINDOW_MAX_NODES, GEO_WORLD_WINDOW_MAX_EDGES in
// backend/core/network/projections/binary/constants.py). Its twin literal lives
// in backend/tests/api/network/test_geo_window_artifact_build.py as WORLD_QUERY. If this
// string changes, every first map read is a build again.
const WORLD_ARTIFACT_QUERY =
  "space=lnglat&max_nodes=100000&max_edges=200000&include_labels=true" +
  "&min_x=-180&min_y=-90&max_x=180&max_y=90";

const DEFAULT_FILTERS: NetworkFilters = {
  entity_types: [],
  relationship_types: [],
  min_mention_count: 1,
  max_nodes: DEFAULT_NETWORK_NODE_WINDOW,
  center_entity_ids: [],
  hops: 1,
  property_filters: {},
};

describe("the geographic pane's first request", () => {
  it("asks for the artifact the projection prewarms", () => {
    const tile = quantizeViewportTile(GEO_WORLD_BOUNDS, "lnglat");
    const params = buildGeoBinaryGraphParams("p1", DEFAULT_FILTERS, tile, null);
    expect(params.toString()).toBe(`project_id=p1&${WORLD_ARTIFACT_QUERY}`);
  });
});
