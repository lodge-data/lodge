import { describe, expect, it } from "vitest";

import { temporalBindingFromStatic } from "./geoTemporalBinding";

describe("temporalBindingFromStatic", () => {
  it("converts logical static coordinate fields to a temporal field binding", () => {
    expect(
      temporalBindingFromStatic({
        geo_binding: {
          kind: "lat_lon",
          lat_property: "location_latitude",
          lon_property: "location_longitude",
        },
        geo_track_binding: {},
      }),
    ).toEqual({
      kind: "lat_lon_series",
      lat_property: "location_latitude",
      lon_property: "location_longitude",
    });
  });

  it("does not overwrite an existing temporal mapping", () => {
    expect(
      temporalBindingFromStatic({
        geo_binding: {
          kind: "lat_lon",
          lat_property: "static_lat",
          lon_property: "static_lon",
        },
        geo_track_binding: {
          kind: "lat_lon_series",
          lat_property: "history_lat",
          lon_property: "history_lon",
        },
      }),
    ).toBeNull();
  });
});
