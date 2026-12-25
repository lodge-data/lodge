import { describe, expect, it } from "vitest";
import { MAX_VALUE_MENU_REFS, parseValueMenuRequest } from "./valueMenuRequest";

const ENTITY = "a0000135-1111-4a5b-9c3d-000000000001";
const RELATIONSHIP = "a0000135-1111-4a5b-9c3d-0000000000aa";

describe("parseValueMenuRequest", () => {
  it("accepts entity, property and relationship references", () => {
    expect(
      parseValueMenuRequest({
        x: 10,
        y: 20,
        refs: [
          { entityId: ENTITY, property: "height_in" },
          { relationshipId: RELATIONSHIP },
        ],
        derived: true,
      }),
    ).toEqual({
      ok: true,
      request: {
        x: 10,
        y: 20,
        refs: [
          { entityId: ENTITY, property: "height_in" },
          { relationshipId: RELATIONSHIP },
        ],
        derived: true,
      },
    });
  });

  it("drops fields a frame adds beyond the reference shape", () => {
    const parsed = parseValueMenuRequest({
      x: 1,
      y: 2,
      refs: [{ entityId: ENTITY, href: "javascript:alert(1)" }],
      derived: "yes",
    });
    expect(parsed).toEqual({
      ok: true,
      request: { x: 1, y: 2, refs: [{ entityId: ENTITY }], derived: false },
    });
  });

  it.each([
    ["no references", { x: 0, y: 0, refs: [] }],
    ["a non-UUID id", { x: 0, y: 0, refs: [{ entityId: "../admin" }] }],
    ["both an entity and a relationship", { x: 0, y: 0, refs: [{ entityId: ENTITY, relationshipId: RELATIONSHIP }] }],
    ["an empty property", { x: 0, y: 0, refs: [{ entityId: ENTITY, property: "" }] }],
    ["an overlong property", { x: 0, y: 0, refs: [{ entityId: ENTITY, property: "p".repeat(129) }] }],
    ["a non-finite point", { x: Number.NaN, y: 0, refs: [{ entityId: ENTITY }] }],
    ["a point far off screen", { x: 5_000_000, y: 0, refs: [{ entityId: ENTITY }] }],
    ["not an object", "value-context"],
  ])("refuses %s", (_label, data) => {
    expect(parseValueMenuRequest(data)).toEqual({ ok: false, reason: "malformed" });
  });

  it("refuses the whole request when one reference is bad", () => {
    expect(
      parseValueMenuRequest({
        x: 0,
        y: 0,
        refs: [{ entityId: ENTITY }, { entityId: "nope" }],
      }),
    ).toEqual({ ok: false, reason: "malformed" });
  });

  it("refuses a list longer than the menu shows, with its size", () => {
    const refs = Array.from({ length: MAX_VALUE_MENU_REFS + 1 }, () => ({ entityId: ENTITY }));
    expect(parseValueMenuRequest({ x: 0, y: 0, refs })).toEqual({
      ok: false,
      reason: "too_many_refs",
      count: MAX_VALUE_MENU_REFS + 1,
    });
  });
});
