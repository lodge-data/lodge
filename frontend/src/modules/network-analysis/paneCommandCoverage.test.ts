/**
 * A pane command that names nothing the pane acts on must SAY so.
 *
 * The failure this prevents is the quietest one a command surface has: an
 * app nests the fields one level too deep, the pane reports success, and the
 * operator watches a sidebar that does nothing with no error anywhere. It
 * cost a real dashboard its whole layer rail.
 */
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import { FILTER_COMMAND_FIELDS } from "./paneHandle";
import {
  HANDLE_COMMAND_FIELDS,
  commandFieldsNotActedOn,
} from "./useCanvasCommandHandle";

describe("commandFieldsNotActedOn", () => {
  it("passes a command that names a field the pane acts on", () => {
    expect(commandFieldsNotActedOn({ entity_types: ["country"] })).toBeNull();
    expect(
      commandFieldsNotActedOn({ center_entity_id: "x", hops: 1 }),
    ).toBeNull();
    expect(commandFieldsNotActedOn({ reset: true })).toBeNull();
    expect(commandFieldsNotActedOn({ search_query: "flood" })).toBeNull();
    expect(commandFieldsNotActedOn({ node_size: "connections" })).toBeNull();
    // The pre-node_size spelling still reaches the pane.
    expect(commandFieldsNotActedOn({ size_metric: "degree" })).toBeNull();
  });

  it("passes every geo_ field without listing them one by one", () => {
    expect(commandFieldsNotActedOn({ geo_map_mode: "regions" })).toBeNull();
    expect(commandFieldsNotActedOn({ geo_camera: {} })).toBeNull();
    expect(commandFieldsNotActedOn({ geo_temporal: null })).toBeNull();
  });

  it("passes the fields the embed layer consumes before the pane sees them", () => {
    expect(commandFieldsNotActedOn({ view_mode: "geographic" })).toBeNull();
    expect(commandFieldsNotActedOn({ show_filters_panel: true })).toBeNull();
  });

  it("names the fields of a command that reaches nothing", () => {
    // The exact shape that broke a dashboard: the filter fields are top
    // level, not nested under a "filters" key.
    expect(
      commandFieldsNotActedOn({ filters: { entity_types: ["country"] } }),
    ).toBe("filters");
    expect(commandFieldsNotActedOn({ layer: "natural_hazard", zoom: 4 })).toBe(
      "layer, zoom",
    );
  });

  it("says so plainly when the command is empty", () => {
    expect(commandFieldsNotActedOn({})).toBe("nothing at all");
  });
});

/**
 * The two field lists are hand-maintained, and nothing in the type system ties
 * them to the ``if (cmd.x)`` chain they describe. That makes drift the natural
 * failure mode, in both directions:
 *
 *   - a field handled but never listed makes ``commandFieldsNotActedOn``
 *     report "acts on nothing" for a command that works, and
 *   - a field listed but never handled restores the exact silent no-op this
 *     whole mechanism exists to catch.
 *
 * Reading the source is unusual for a unit test and deliberate here: the
 * source IS the contract, so the check has to be downstream of it rather than
 * a second transcription of the same names.
 */
describe("command field lists track the code that handles them", () => {
  const read = (name: string) =>
    readFileSync(new URL(`./${name}`, import.meta.url), "utf8");

  const handleSource = read("useCanvasCommandHandle.ts");
  const filterSource = read("paneHandle.ts");
  // The handle delegates node_size / size_metric parsing here.
  const nodeSizeSource = read("nodeSize.ts");
  const sources = `${handleSource}\n${filterSource}\n${nodeSizeSource}`;

  /** Field names the code actually reads off a command object. */
  const referenced = new Set<string>();
  for (const m of sources.matchAll(/\bcmd\.([A-Za-z_][A-Za-z0-9_]*)/g)) {
    referenced.add(m[1]);
  }
  for (const m of sources.matchAll(/"([A-Za-z_][A-Za-z0-9_]*)"\s+in\s+cmd\b/g)) {
    referenced.add(m[1]);
  }

  const declared = new Set([...FILTER_COMMAND_FIELDS, ...HANDLE_COMMAND_FIELDS]);

  it("declares every command field the code reads", () => {
    const handledButUnlisted = [...referenced].filter(
      (name) => !declared.has(name) && !name.startsWith("geo_"),
    );
    expect(handledButUnlisted).toEqual([]);
  });

  it("handles every command field it declares", () => {
    // The embed layer consumes these before the pane sees the command, so
    // they are listed on purpose without a `cmd.` read in either file.
    const consumedUpstream = new Set([
      "view_mode",
      "pane_index",
      "show_filters_panel",
    ]);
    const listedButUnhandled = [...declared].filter(
      (name) => !referenced.has(name) && !consumedUpstream.has(name),
    );
    expect(listedButUnhandled).toEqual([]);
  });

  it("found the source at all, so a bad path cannot pass both checks", () => {
    expect(referenced.size).toBeGreaterThan(10);
    expect(declared.size).toBeGreaterThan(10);
  });
});
