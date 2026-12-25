import { describe, expect, it } from "vitest";

import { CANVAS_HUES } from "@/modules/canvas";
import type { AssetKind } from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";

import { assetKindHue } from "./lineageHue";

/** Kinds a lineage graph routinely shows, so a silent palette change here
 *  would be visible on real graphs. */
const COMMON_KINDS: AssetKind[] = [
  "entity",
  "datatable",
  "document",
  "file",
  "transform",
  "connector",
] as AssetKind[];

describe("assetKindHue", () => {
  it("resolves a hue for the kinds lineage graphs actually show", () => {
    for (const kind of COMMON_KINDS) {
      const hue = assetKindHue(kind);
      expect(hue, `${kind} should resolve to a canvas hue`).not.toBeNull();
      expect(CANVAS_HUES).toContain(hue!);
    }
  });

  it("gives different kinds different hues, so the rail distinguishes them", () => {
    // A rail that coloured every kind the same would be decoration, not
    // information.
    const hues = new Set(COMMON_KINDS.map((kind) => assetKindHue(kind)));
    expect(hues.size).toBeGreaterThan(1);
  });

  it("agrees with the accent class the rest of Lodge renders for the kind", () => {
    // The hue is derived from `accentTextClass`; if that token shape changes,
    // this catches it rather than the rail silently falling back to neutral.
    for (const kind of COMMON_KINDS) {
      expect(getAssetKindMeta(kind).accentTextClass).toMatch(
        new RegExp(`^text-${assetKindHue(kind)}-\\d+$`),
      );
    }
  });

  it("falls back to null for a kind with no palette hue", () => {
    // Unknown kinds route through the fallback meta, whose accent is
    // `text-muted-foreground` -- not a hue, so the node keeps a neutral rail.
    expect(assetKindHue("not_a_real_kind" as AssetKind)).toBeNull();
  });
});
