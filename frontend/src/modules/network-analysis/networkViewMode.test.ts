import { describe, expect, it } from "vitest";

import {
  NETWORK_VIEW_CAPABILITIES,
  paneViewMode,
  supportsPhysicalView,
  viewModeCapabilities,
  withViewMode,
} from "./networkViewMode";

describe("viewModeCapabilities", () => {
  it("is where a view mode's coordinate space is decided", () => {
    // The pane requests this space and the canvas refuses an artifact packed
    // in the other one. Two literals meant one could be changed alone, and the
    // failure is a map drawing force-layout coordinates as longitudes.
    expect(viewModeCapabilities("geographic").space).toBe("lnglat");
    expect(viewModeCapabilities("relational").space).toBe("projection");
    expect(viewModeCapabilities("spatial").space).toBeNull();
  });

  it("answers for every view mode a pane can be in", () => {
    for (const source of [
      { kind: "ontology" } as const,
      { kind: "ontology", view: "geographic" } as const,
      { kind: "ontology", view: "spatial" } as const,
      { kind: "mapping", id: "m1", name: "Mapping" } as const,
    ]) {
      expect(viewModeCapabilities(paneViewMode(source))).toBeDefined();
    }
    expect(Object.keys(NETWORK_VIEW_CAPABILITIES).sort()).toEqual([
      "geographic",
      "relational",
      "spatial",
    ]);
  });
});

describe("paneViewMode", () => {
  it("reads a source written before geography existed as relational", () => {
    expect(paneViewMode({ kind: "ontology" })).toBe("relational");
    expect(paneViewMode({ kind: "mapping", id: "m1", name: "Mapping" })).toBe(
      "relational",
    );
  });

  it("round trips through withViewMode", () => {
    const geographic = withViewMode({ kind: "ontology" }, "geographic");
    expect(paneViewMode(geographic)).toBe("geographic");
    expect(paneViewMode(withViewMode(geographic, "relational"))).toBe(
      "relational",
    );
    expect(paneViewMode(withViewMode(geographic, "spatial"))).toBe("spatial");
  });

  it("leaves a source with no placement data alone", () => {
    const mapping = { kind: "mapping", id: "m1", name: "Mapping" } as const;
    expect(supportsPhysicalView(mapping)).toBe(false);
    expect(withViewMode(mapping, "geographic")).toEqual(mapping);
  });
});
