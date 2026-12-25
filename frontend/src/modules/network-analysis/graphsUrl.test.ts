import { describe, expect, it } from "vitest";
import type { NetworkSourceSelection } from "./DatasetSwitcher";
import {
  decodeSource,
  encodeSource,
  paneIdentityKey,
  parseGraphsFromParams,
  writeGraphsToParams,
} from "./graphsUrl";

const MAPPING_ID = "11111111-1111-4111-8111-111111111111";
const PUBLICATION_ID = "22222222-2222-4222-8222-222222222222";

describe("view mode in the slot token", () => {
  it("omits the token for the relational default", () => {
    expect(encodeSource({ kind: "ontology" })).toBe("ontology");
    expect(encodeSource({ kind: "ontology", view: "relational" })).toBe(
      "ontology",
    );
  });

  it("round-trips a geographic ontology pane", () => {
    const source: NetworkSourceSelection = {
      kind: "ontology",
      view: "geographic",
    };
    expect(encodeSource(source)).toBe("ontology:geographic");
    expect(decodeSource("ontology:geographic")).toEqual(source);
  });

  it("round-trips a spatial ontology pane", () => {
    const source: NetworkSourceSelection = {
      kind: "ontology",
      view: "spatial",
    };
    expect(encodeSource(source)).toBe("ontology:spatial");
    expect(decodeSource("ontology:spatial")).toEqual(source);
    expect(paneIdentityKey(source)).toBe("ontology");
  });

  it("reads a pre-geography link as relational", () => {
    expect(decodeSource("ontology")).toEqual({ kind: "ontology" });
    expect(decodeSource(`mapping:${MAPPING_ID}:Funders`)).toEqual({
      kind: "mapping",
      id: MAPPING_ID,
      name: "Funders",
    });
  });

  it("degrades an unrecognised view token to relational", () => {
    expect(decodeSource("ontology:isometric")).toEqual({ kind: "ontology" });
  });

  it("still rejects a malformed non-ontology slot", () => {
    expect(decodeSource("mapping:not-a-uuid:X")).toBeNull();
    expect(decodeSource("publication:not-a-uuid:X")).toBeNull();
  });

  it("keeps the mode attached to its own pane when a slot is dropped", () => {
    // g0 is unusable, so the returned array is compacted and the
    // geographic pane lands at index 0. A parallel v0..v3 family read
    // by index would hand it g0's mode instead.
    const params = new URLSearchParams({
      g0: "mapping:not-a-uuid:Broken",
      g1: "ontology:geographic",
      g2: `publication:${PUBLICATION_ID}:Q2`,
    });
    expect(parseGraphsFromParams(params)).toEqual([
      { kind: "ontology", view: "geographic" },
      { kind: "publication", id: PUBLICATION_ID, name: "Q2" },
    ]);
  });

  it("survives a write/read round trip through the params", () => {
    const graphs: NetworkSourceSelection[] = [
      { kind: "ontology", view: "geographic" },
      { kind: "ontology" },
      { kind: "mapping", id: MAPPING_ID, name: "My: Net" },
    ];
    const params = new URLSearchParams(writeGraphsToParams(graphs));
    expect(parseGraphsFromParams(params)).toEqual(graphs);
  });

  it("keeps the pane identity stable across a mode toggle", () => {
    expect(paneIdentityKey({ kind: "ontology", view: "geographic" })).toBe(
      paneIdentityKey({ kind: "ontology" }),
    );
  });
});
