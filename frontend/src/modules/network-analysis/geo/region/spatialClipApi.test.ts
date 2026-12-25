import { describe, expect, it } from "vitest";

import { geometryTargets } from "./spatialClipApi";

describe("geometryTargets", () => {
  it("keeps the tables that declare exactly one geometry column", () => {
    const targets = geometryTargets([
      {
        id: "t1",
        display_name: "Service areas",
        row_count: 12,
        columns: [
          { name: "site", type: "TEXT" },
          { name: "area", type: "geometry" },
        ],
      },
      {
        id: "t2",
        display_name: "Roster",
        row_count: 3,
        columns: [{ name: "name", type: "TEXT" }],
      },
    ]);

    expect(targets).toEqual([
      {
        id: "t1",
        displayName: "Service areas",
        rowCount: 12,
        geometryColumn: "area",
      },
    ]);
  });

  it("drops a table carrying two geometry columns instead of guessing", () => {
    // The server refuses it with a 422; offering it would put that refusal
    // behind a click and a name the analyst already typed.
    const targets = geometryTargets([
      {
        id: "t3",
        display_name: "Two shapes",
        columns: [
          { name: "a", type: "GEOMETRY" },
          { name: "b", type: "GEOMETRY" },
        ],
      },
    ]);

    expect(targets).toEqual([]);
  });

  it("survives a list route that returned no column data", () => {
    expect(geometryTargets([{ id: "t4", display_name: "Unknown" }])).toEqual([]);
  });
});
