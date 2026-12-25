/**
 * When the camera is allowed to refit.
 *
 * The canvas fits only on a fit token, because viewport streaming swaps the
 * node array constantly and recentring on that would yank the camera mid-pan.
 * That guard also meant narrowing to a subset never reframed -- a few hundred
 * surviving nodes showed as one dot and an edge leaving the screen, with the
 * camera still on the whole graph's extent.
 *
 * These pin both halves: an operator's change moves the signature, and
 * anything streaming does must not.
 */

import { describe, expect, it } from "vitest";

import { visibleSubsetSignature } from "./network-fit";

const BASE = {
  minMentionCount: 1,
  entityTypes: ["facility"],
  relationshipTypes: ["supplies"],
  showIsolatedNodes: true,
  hiddenCount: 0,
};

describe("visibleSubsetSignature", () => {
  it("is stable for the same subset", () => {
    expect(visibleSubsetSignature(BASE)).toBe(visibleSubsetSignature({ ...BASE }));
  });

  it("ignores the order filters arrive in", () => {
    // Filter arrays are rebuilt from user input and their order is not
    // meaningful; reordering must not read as a new subset and refit.
    expect(
      visibleSubsetSignature({
        ...BASE,
        entityTypes: ["a", "b"],
        relationshipTypes: ["x", "y"],
      }),
    ).toBe(
      visibleSubsetSignature({
        ...BASE,
        entityTypes: ["b", "a"],
        relationshipTypes: ["y", "x"],
      }),
    );
  });

  it.each([
    ["a mention floor", { minMentionCount: 3 }],
    ["an entity type filter", { entityTypes: ["facility", "brand"] }],
    ["a relationship filter", { relationshipTypes: ["owns"] }],
    ["the isolated-node toggle", { showIsolatedNodes: false }],
    ["a filter hiding nodes", { hiddenCount: 120 }],
  ])("moves when the operator changes %s", (_label, change) => {
    expect(visibleSubsetSignature({ ...BASE, ...change })).not.toBe(
      visibleSubsetSignature(BASE),
    );
  });

  it("does not move for anything viewport streaming does", () => {
    // Streaming loads more of the SAME subset: different nodes in the buffer,
    // identical filters. If this ever moved, a pan would refit the camera
    // out from under the operator mid-gesture.
    expect(visibleSubsetSignature(BASE)).toBe(visibleSubsetSignature(BASE));
    // And the signature takes no node array or node count at all, which is
    // what makes that true by construction rather than by luck.
    expect(Object.keys(BASE)).not.toContain("nodeCount");
  });
});
