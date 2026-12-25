import { describe, expect, it } from "vitest";

import type { DriftCause, DriftExplanation } from "./checksApi";
import { causeBlocks, changeCount, sharedCause } from "./driftCauses";
import type { DriftGroup, Listed } from "./driftGroups";

const cause = (group: string, text = group): DriftCause => ({
  id: `${group}|${text}`,
  kind: "link_removed",
  at: "2026-12-15T04:41:18+00:00",
  by: "Sync of Acme athletes - master",
  text,
  source: null,
  rule: null,
  group,
});

const why = (
  found: DriftCause | null,
  checked = "2026-12-14T20:47:00+00:00",
): DriftExplanation => ({
  requires: [],
  holds: { held: [], lines: [] },
  cause: found,
  checked_since: checked,
  recorded_from: null,
});

const item = (
  persona: string,
  lost: string[],
  explanations?: Record<string, DriftExplanation>,
  gained: string[] = [],
): Listed => ({
  persona_id: persona,
  persona,
  group: "entity:person",
  gained,
  lost,
  explanations,
});

const change = (items: Listed[]): DriftGroup => ({
  key: "k",
  group: "entity:person",
  gained: items[0].gained,
  lost: items[0].lost,
  items,
});

describe("causeBlocks", () => {
  it("puts records one sync moved under that one cause", () => {
    const sync = cause("link_removed|run-1|mapping");
    const blocks = causeBlocks(
      change([item("Adrian", ["a", "b"], { a: why(sync), b: why(sync) })]),
    );

    expect(blocks).toHaveLength(1);
    expect(blocks[0].records).toEqual(["a", "b"]);
    expect(blocks[0].lines.map((line) => line.cause)).toEqual([sync]);
  });

  it("separates records with different causes, named causes before unexplained ones", () => {
    const blocks = causeBlocks(
      change([
        item("Adrian", ["a", "b", "c"], {
          a: why(null),
          b: why(cause("grant_removed|x|rule")),
          c: why(cause("link_removed|run-1|mapping")),
        }),
      ]),
    );

    expect(blocks.map((block) => block.records)).toEqual([["b"], ["c"], ["a"]]);
    expect(blocks[2].lines[0].cause).toBeNull();
    expect(blocks[2].checkedSince).toBe("2026-12-14T20:47:00+00:00");
  });

  it("names each persona's cause when the personas of one change differ", () => {
    const blocks = causeBlocks(
      change([
        item("Adrian", ["a"], {
          a: why(cause("grant_removed|1|r", "Adrian no longer holds X")),
        }),
        item("Lena", ["a"], {
          a: why(cause("grant_removed|2|r", "Lena no longer holds X")),
        }),
      ]),
    );

    expect(blocks).toHaveLength(1);
    expect(blocks[0].lines.map((line) => line.personas)).toEqual([
      ["Adrian"],
      ["Lena"],
    ]);
  });

  it("keeps checks run before causes were recorded apart, last", () => {
    const blocks = causeBlocks(
      change([
        item("Adrian", ["a", "b"], { a: why(cause("link_removed|r|m")) }),
      ]),
    );

    expect(blocks.map((block) => block.records)).toEqual([["a"], ["b"]]);
    expect(blocks[1].lines[0].cause).toBeUndefined();
  });

  it("splits a change's lost and gained records even under one cause", () => {
    const sync = cause("link_removed|run-1|mapping");
    const blocks = causeBlocks(
      change([item("Adrian", ["a"], { a: why(sync), b: why(sync) }, ["b"])]),
    );

    expect(blocks.map((block) => [block.opens, block.records])).toEqual([
      [false, ["a"]],
      [true, ["b"]],
    ]);
  });

  it("keeps each record's own line when one sync run removed a different link per row", () => {
    const run = "link_removed|run-1|mapping";
    const blocks = causeBlocks(
      change([
        item("Adrian", ["a", "b"], {
          a: why(
            cause(run, "Removed the link Adrian manages Corin Walden (row 9)"),
          ),
          b: why(
            cause(run, "Removed the link Adrian manages Tycho Frost (row 33)"),
          ),
        }),
      ]),
    );

    expect(blocks).toHaveLength(1);
    const [line] = blocks[0].lines;
    expect(sharedCause(line)).toBeNull();
    expect(changeCount(line)).toBe(2);
    expect(line.byRecord.b.text).toBe(
      "Removed the link Adrian manages Tycho Frost (row 33)",
    );
  });

  it("counts one change once when it moved two records", () => {
    const link = cause("link_removed|run-1|mapping", "Removed the link");
    const blocks = causeBlocks(
      change([item("Adrian", ["a", "b"], { a: why(link), b: why(link) })]),
    );

    const [line] = blocks[0].lines;
    expect(changeCount(line)).toBe(1);
    expect(sharedCause(line)).toEqual(link);
  });
});
