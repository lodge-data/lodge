import { describe, expect, it } from "vitest";

import { dropEdgeAt, moveIdTo } from "./dragReorder";

describe("moveIdTo", () => {
  const ids = ["a", "b", "c", "d"];

  it("puts the dragged id on the chosen side of the target", () => {
    expect(moveIdTo(ids, "a", "c", "before")).toEqual(["b", "a", "c", "d"]);
    expect(moveIdTo(ids, "a", "c", "after")).toEqual(["b", "c", "a", "d"]);
    expect(moveIdTo(ids, "d", "a", "before")).toEqual(["d", "a", "b", "c"]);
    expect(moveIdTo(ids, "b", "d", "after")).toEqual(["a", "c", "d", "b"]);
  });

  it("keeps the order when the target is missing", () => {
    expect(moveIdTo(ids, "a", "z", "after")).toBe(ids);
  });
});

describe("dropEdgeAt", () => {
  it("splits the item at its horizontal middle", () => {
    const rect = { left: 100, width: 50 } as DOMRect;
    expect(dropEdgeAt(rect, 110)).toBe("before");
    expect(dropEdgeAt(rect, 125)).toBe("after");
  });
});
