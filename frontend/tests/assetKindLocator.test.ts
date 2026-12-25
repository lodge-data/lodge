import { describe, expect, it } from "vitest";

import {
  buildLocatorSuffix,
  parseLocatorFromUrl,
} from "../src/modules/workspace/assetKindLocator";

describe("buildLocatorSuffix", () => {
  it("returns empty string when locator is null/undefined", () => {
    expect(buildLocatorSuffix("document", null)).toBe("");
    expect(buildLocatorSuffix("document", undefined)).toBe("");
  });

  it("returns empty string for kinds without a handler", () => {
    // ``entity`` doesn't have a locator handler — an entity citation
    // points at the entity page itself, no in-page anchor needed.
    // Most non-workspace kinds have no in-page locator anchor unless
    // they participate in the generic locator contract.
    expect(buildLocatorSuffix("entity", { paragraph_id: 5 })).toBe("");
    expect(buildLocatorSuffix("operations_workspace", { paragraph_id: 0 })).toBe(
      "",
    );
  });

  it("uses the generic locator contract for document sublocators beyond paragraph_id", () => {
    const built = buildLocatorSuffix("document", {
      start_offset: 12,
      end_offset: 30,
    });
    expect(built).toMatch(/^#locator=/);
    expect(parseLocatorFromUrl("document", "", built)).toEqual({
      start_offset: 12,
      end_offset: 30,
    });
    expect(buildLocatorSuffix("document", {})).toBe("");
  });

  it("serializes a document paragraph locator to #paragraph=N", () => {
    expect(buildLocatorSuffix("document", { paragraph_id: 0 })).toBe(
      "#paragraph=0",
    );
    expect(buildLocatorSuffix("document", { paragraph_id: 42 })).toBe(
      "#paragraph=42",
    );
  });

  it("rejects non-numeric paragraph_id without building a URL", () => {
    expect(
      buildLocatorSuffix("document", { paragraph_id: "twelve" as unknown }),
    ).toBe("");
    expect(buildLocatorSuffix("document", { paragraph_id: NaN })).toBe("");
  });

  it("serializes a document workspace paragraph locator to #paragraph=N", () => {
    expect(buildLocatorSuffix("document_workspace", { paragraph_id: 3 })).toBe(
      "#paragraph=3",
    );
  });

  it("uses generic locator links for contracted non-workspace locator kinds", () => {
    const entityBuilt = buildLocatorSuffix("entity", {
      property: "job_title",
    });
    expect(entityBuilt).toMatch(/^#locator=/);
    expect(parseLocatorFromUrl("entity", "", entityBuilt)).toEqual({
      property: "job_title",
    });

    const transformBuilt = buildLocatorSuffix("transform", {
      step: "normalize",
      output_name: "contacts",
    });
    expect(transformBuilt).toMatch(/^#locator=/);
    expect(parseLocatorFromUrl("transform", "", transformBuilt)).toEqual({
      step: "normalize",
      output_name: "contacts",
    });

    const networkBuilt = buildLocatorSuffix("network_mapping", {
      node_id: "x",
    });
    expect(networkBuilt).toMatch(/^#locator=/);
    expect(parseLocatorFromUrl("network_mapping", "", networkBuilt)).toEqual({
      node_id: "x",
    });
  });
});

describe("parseLocatorFromUrl", () => {
  it("returns null when the URL has no locator extension", () => {
    expect(parseLocatorFromUrl("document", "", "")).toBeNull();
    expect(parseLocatorFromUrl("document", "?q=x", "")).toBeNull();
  });

  it("returns null for kinds without a handler", () => {
    expect(parseLocatorFromUrl("entity", "", "#paragraph=12")).toBeNull();
  });

  it("parses a document URL with #paragraph=N", () => {
    expect(parseLocatorFromUrl("document", "", "#paragraph=12")).toEqual({
      paragraph_id: 12,
    });
    expect(parseLocatorFromUrl("document", "", "#paragraph=0")).toEqual({
      paragraph_id: 0,
    });
  });

  it("parses a document URL whose hash already-trimmed", () => {
    expect(parseLocatorFromUrl("document", "", "paragraph=4")).toEqual({
      paragraph_id: 4,
    });
  });

  it("returns null when paragraph value is non-integer", () => {
    expect(parseLocatorFromUrl("document", "", "#paragraph=abc")).toBeNull();
    expect(parseLocatorFromUrl("document", "", "#paragraph=-1")).toBeNull();
    expect(parseLocatorFromUrl("document", "", "#paragraph=2.5")).toBeNull();
  });

  it("parses a document workspace URL with #paragraph=N", () => {
    expect(
      parseLocatorFromUrl("document_workspace", "", "#paragraph=8"),
    ).toEqual({
      paragraph_id: 8,
    });
  });


  it("returns null when hash has unrelated key for the kind", () => {
    expect(parseLocatorFromUrl("document", "", "#cell=5")).toBeNull();
  });
});

describe("build/parse roundtrip", () => {
  it("document paragraph roundtrips cleanly", () => {
    const built = buildLocatorSuffix("document", { paragraph_id: 7 });
    expect(built).toBe("#paragraph=7");
    expect(parseLocatorFromUrl("document", "", built)).toEqual({
      paragraph_id: 7,
    });
  });

  it("document workspace paragraph roundtrips cleanly", () => {
    const built = buildLocatorSuffix("document_workspace", {
      paragraph_id: 6,
    });
    expect(built).toBe("#paragraph=6");
    expect(parseLocatorFromUrl("document_workspace", "", built)).toEqual({
      paragraph_id: 6,
    });
  });


});


describe("datatable locator handlers", () => {
  it("serializes row_ids as a comma-separated #rows= list", () => {
    expect(buildLocatorSuffix("datatable", { row_ids: [1, 4, 7] })).toBe(
      "#rows=1,4,7",
    );
  });

  it("serializes row_range as a-b notation alongside ids", () => {
    expect(
      buildLocatorSuffix("datatable", {
        row_ids: [1, 2],
        row_range: [5, 9],
      }),
    ).toBe("#rows=1,2,5-9");
  });

  it("serializes a bare row_range without ids", () => {
    expect(buildLocatorSuffix("datatable", { row_range: [10, 20] })).toBe(
      "#rows=10-20",
    );
  });

  it("rejects negative + fractional row indices", () => {
    expect(buildLocatorSuffix("datatable", { row_ids: [-1, 1.5, 2] })).toBe(
      "#rows=2",
    );
  });

  it("rejects an invalid row_range (end < start)", () => {
    expect(buildLocatorSuffix("datatable", { row_range: [9, 4] })).toBe("");
  });

  it("caps the serialized row_ids list at MAX_ROW_IDS_IN_URL (100)", () => {
    const huge = Array.from({ length: 250 }, (_, i) => i);
    const built = buildLocatorSuffix("datatable", { row_ids: huge });
    const ids = built.replace("#rows=", "").split(",");
    expect(ids).toHaveLength(100);
    expect(ids[0]).toBe("0");
    expect(ids[99]).toBe("99");
  });

  it("parses #rows= back into row_ids and row_range", () => {
    expect(parseLocatorFromUrl("datatable", "", "#rows=1,2,5-9")).toEqual({
      row_ids: [1, 2],
      row_range: [5, 9],
    });
  });

  it("parses a single-row #rows= into just row_ids", () => {
    expect(parseLocatorFromUrl("datatable", "", "#rows=7")).toEqual({
      row_ids: [7],
    });
  });

  it("returns null for an empty / no-token #rows= hash", () => {
    expect(parseLocatorFromUrl("datatable", "", "#rows=")).toBeNull();
    expect(parseLocatorFromUrl("datatable", "", "")).toBeNull();
  });

  it("skips malformed tokens but keeps the rest", () => {
    expect(parseLocatorFromUrl("datatable", "", "#rows=1,xyz,3")).toEqual({
      row_ids: [1, 3],
    });
  });

  it("rejects a range token with end < start", () => {
    expect(parseLocatorFromUrl("datatable", "", "#rows=9-4")).toBeNull();
  });

  it("rejects multi-dash tokens that would silently truncate", () => {
    // Arrange/Act/Assert — a hostile URL like ``#rows=5-10-15`` must
    // not be silently rebuilt as ``[5, 10]``: it's malformed and
    // should drop entirely so a partial-trust URL can't smuggle hidden
    // structure past the parser.
    expect(parseLocatorFromUrl("datatable", "", "#rows=5-10-15")).toBeNull();
  });

  it("rejects negative-looking range tokens (empty start coerces to 0)", () => {
    // ``-5``.split("-") yields ``["", "5"]``; without strict validation
    // an empty start would parse to 0 and produce a phantom range
    // ``[0, 5]``. The parser must reject this.
    expect(parseLocatorFromUrl("datatable", "", "#rows=-5")).toBeNull();
  });

  it("rejects non-decimal numeric forms in row tokens", () => {
    // Hex, scientific, decimal-with-fraction-zero, whitespace-padded —
    // all rejected so the URL grammar is strictly ``[0-9]+``. A URL
    // like ``#rows=1e5`` must not silently insert row 100000.
    expect(parseLocatorFromUrl("datatable", "", "#rows=1e5")).toBeNull();
    expect(parseLocatorFromUrl("datatable", "", "#rows=0x10")).toBeNull();
    expect(parseLocatorFromUrl("datatable", "", "#rows=5.0")).toBeNull();
    expect(parseLocatorFromUrl("datatable", "", "#rows=+5")).toBeNull();
  });

  it("roundtrips row_ids + row_range cleanly", () => {
    const original = {
      row_ids: [1, 3],
      row_range: [10, 12] as [number, number],
    };
    const built = buildLocatorSuffix("datatable", original);
    expect(parseLocatorFromUrl("datatable", "", built)).toEqual(original);
  });

  it("roundtrips contracted table sublocators through the generic locator payload", () => {
    const original = {
      row_key:
        "0c8aac0545f5e980f51a1fc4503cf7781e175f5b270b84ef6778770961884914",
      column: "Price",
      cell: { row_key: "row-21", column: "Price" },
      transaction_id: "47e27becd5a0954c",
    };
    const built = buildLocatorSuffix("datatable", original);
    expect(built).toMatch(/^#locator=/);
    expect(parseLocatorFromUrl("datatable", "", built)).toEqual(original);
  });
});

describe("spreadsheet_workspace locator handlers", () => {
  it("serializes range alone to #range=A1:C5", () => {
    expect(
      buildLocatorSuffix("spreadsheet_workspace", { range: "A1:C5" }),
    ).toBe("#range=A1%3AC5");
  });

  it("serializes sheet + range together", () => {
    const built = buildLocatorSuffix("spreadsheet_workspace", {
      sheet: "Sheet1",
      range: "B2:D4",
    });
    expect(built).toContain("sheet=Sheet1");
    expect(built).toContain("range=B2%3AD4");
  });

  it("serializes cell_addresses as a comma-separated cells= list", () => {
    expect(
      buildLocatorSuffix("spreadsheet_workspace", {
        cell_addresses: ["A1", "B2", "C3"],
      }),
    ).toBe("#cells=A1%2CB2%2CC3");
  });

  it("rejects malformed range and sheet name", () => {
    expect(
      buildLocatorSuffix("spreadsheet_workspace", {
        range: "not-a-range",
        sheet: "../../etc/passwd",
      }),
    ).toBe("");
  });

  it("filters out malformed cell addresses", () => {
    const built = buildLocatorSuffix("spreadsheet_workspace", {
      cell_addresses: ["A1", "notacell", "B2"],
    });
    expect(built).toBe("#cells=A1%2CB2");
  });

  it("parses #sheet=X&range=A1:C5 into sheet + range", () => {
    expect(
      parseLocatorFromUrl(
        "spreadsheet_workspace",
        "",
        "#sheet=Sheet1&range=A1%3AC5",
      ),
    ).toEqual({ sheet: "Sheet1", range: "A1:C5" });
  });

  it("parses #cells=A1,B2,C3 into cell_addresses", () => {
    expect(
      parseLocatorFromUrl("spreadsheet_workspace", "", "#cells=A1%2CB2%2CC3"),
    ).toEqual({ cell_addresses: ["A1", "B2", "C3"] });
  });

  it("ignores malformed range / sheet values from the URL", () => {
    expect(
      parseLocatorFromUrl(
        "spreadsheet_workspace",
        "",
        "#range=garbage&sheet=../../passwd",
      ),
    ).toBeNull();
  });

  it("roundtrips a sheet + range locator", () => {
    const original = { sheet: "Sales", range: "A1:Z100" };
    const built = buildLocatorSuffix("spreadsheet_workspace", original);
    expect(parseLocatorFromUrl("spreadsheet_workspace", "", built)).toEqual(
      original,
    );
  });

  it("rejects sheet names with shell-injection or path-traversal characters", () => {
    expect(
      buildLocatorSuffix("spreadsheet_workspace", {
        sheet: "Sales; rm -rf /",
        range: "A1:B2",
      }),
    ).toBe("#range=A1%3AB2");
  });
});


describe("network_workspace locator handlers", () => {
  const nodeUuid = "a0000114-0000-4000-9000-000000000114";
  const entityUuid = "a0000122-0000-4000-8000-000000000122";

  it("serializes node_id to ?node=<uuid>", () => {
    expect(buildLocatorSuffix("network_workspace", { node_id: nodeUuid })).toBe(
      `?node=${nodeUuid}`,
    );
  });

  it("serializes stable non-UUID mapping node ids", () => {
    expect(
      buildLocatorSuffix("network_workspace", { node_id: "acct-42" }),
    ).toBe("?node=acct-42");
  });

  it("falls back to entity_id when node_id is absent", () => {
    expect(
      buildLocatorSuffix("network_workspace", { entity_id: entityUuid }),
    ).toBe(`?node=${entityUuid}&entity=${entityUuid}`);
  });

  it("prefers node_id when both are present", () => {
    expect(
      buildLocatorSuffix("network_workspace", {
        node_id: nodeUuid,
        entity_id: entityUuid,
      }),
    ).toBe(`?node=${nodeUuid}&entity=${entityUuid}`);
  });

  it("rejects unsafe node values to prevent query injection", () => {
    expect(
      buildLocatorSuffix("network_workspace", {
        node_id: "../../etc/passwd",
      }),
    ).toBe("");
    expect(
      buildLocatorSuffix("network_workspace", {
        entity_id: "<script>alert(1)</script>",
      }),
    ).toBe("");
    expect(
      buildLocatorSuffix("network_workspace", {
        node_id: "node; DROP TABLE entities",
      }),
    ).toBe("");
  });

  it("returns empty when no field has a valid locator shape", () => {
    expect(
      buildLocatorSuffix("network_workspace", {
        node_id: "not a stable id",
        entity_id: "also-not",
      }),
    ).toBe("");
    expect(buildLocatorSuffix("network_workspace", {})).toBe("");
  });

  it("parses ?node=<uuid> back to a node_id-keyed locator", () => {
    expect(
      parseLocatorFromUrl("network_workspace", `?node=${nodeUuid}`, ""),
    ).toEqual({ node_id: nodeUuid });
  });

  it("keeps entity_id while also exposing node_id for downstream selection", () => {
    const built = buildLocatorSuffix("network_workspace", {
      entity_id: entityUuid,
    });
    expect(parseLocatorFromUrl("network_workspace", built, "")).toEqual({
      node_id: entityUuid,
      entity_id: entityUuid,
    });
  });

  it("returns null for malformed node ids in the query string", () => {
    expect(
      parseLocatorFromUrl("network_workspace", "?node=../../passwd", ""),
    ).toBeNull();
  });

  it("ignores unrelated query keys on the same workspace URL", () => {
    expect(
      parseLocatorFromUrl("network_workspace", "?layer=x&segment=y", ""),
    ).toBeNull();
  });

  it("roundtrips a network_workspace locator cleanly", () => {
    const original = { node_id: nodeUuid };
    const built = buildLocatorSuffix("network_workspace", original);
    expect(parseLocatorFromUrl("network_workspace", built, "")).toEqual(
      original,
    );
  });

  it("roundtrips network pin and edge locators when present", () => {
    const pinId = "a0000130-0000-4000-9000-000000000130";
    const original = {
      node_id: "acct-42",
      edge_id: "acct-42_to_acct-7",
      pin_id: pinId,
    };
    const built = buildLocatorSuffix("network_workspace", original);
    expect(built).toBe(
      "?node=acct-42&edge=acct-42_to_acct-7&pin=a0000130-0000-4000-9000-000000000130",
    );
    expect(parseLocatorFromUrl("network_workspace", built, "")).toEqual(
      original,
    );
  });
});

describe("locator contract parity", () => {
  const uuid = "a0000130-0000-4000-9000-000000000130";

  it("preserves every contracted locator field through build and parse", () => {
    const cases = [
      {
        kind: "document" as const,
        locator: {
          paragraph_id: 2,
          chunk_id: "chunk-7",
          chunk_index: 7,
          element_id: "el_9",
          page_number: 3,
          start_offset: 10,
          end_offset: 30,
          workspace_path: "/docs/report.md",
          workspace_document_id: uuid,
          sheet_name: "Sheet 1",
          sheet_index: 0,
          table_index: 1,
          json_pointer: "/rows/0",
        },
      },
      {
        kind: "datatable" as const,
        locator: {
          row_ids: [1, 2],
          row_range: [5, 8],
          row_key: "row-9",
          identity: { phone: "+16085551212" },
          column: "name",
          columns: ["name", "phone"],
          cell: { row_id: 1, column: "name" },
          transaction_id: "tx-123",
          table_index: 0,
        },
      },
      {
        kind: "entity" as const,
        locator: {
          property: "job_title",
          properties: ["job_title", "organization"],
          relationship_id: uuid,
          relationship_property: "role",
        },
      },
      {
        kind: "network_workspace" as const,
        locator: {
          node_id: "node-1",
          entity_id: uuid,
          edge_id: "node-1_node-2",
          pin_id: uuid,
        },
      },
      {
        kind: "spreadsheet_workspace" as const,
        locator: {
          sheet: "Sheet1",
          range: "A1:B2",
          cell_addresses: ["A1", "B2"],
        },
      },
      {
        kind: "published_dataset" as const,
        locator: { section: "summary", fragment_id: "frag-1", page_number: 1 },
      },
      {
        kind: "transform" as const,
        locator: { input_name: "raw", output_name: "clean", step: "dedupe" },
      },
    ];

    for (const { kind, locator } of cases) {
      const built = buildLocatorSuffix(kind, locator);
      expect(built, kind).not.toBe("");
      const search = built.startsWith("?") ? built : "";
      const hash = built.startsWith("#") ? built : "";
      expect(parseLocatorFromUrl(kind, search, hash), kind).toEqual(locator);
    }
  });
});
