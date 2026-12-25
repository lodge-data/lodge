import { describe, expect, it } from "vitest";

import { sourceText, type LocalizedText } from "@/lib/i18n";
import type { OperationRunSummary } from "@/modules/approvals/api";
import {
  citationChecks,
  citationItemLabel,
} from "@/modules/approvals/citationVerification";

const read = (parts: LocalizedText[] | null | undefined) =>
  parts ? parts.map(sourceText).join(" · ") : null;

function factsField(value: unknown): OperationRunSummary["editable_fields"] {
  return {
    parameters: [
      {
        name: "facts",
        label: "Facts",
        readonly: false,
        value,
        schema_fragment: {},
      },
    ],
    target_properties: [],
  };
}

describe("citationChecks", () => {
  it("is absent when the run recorded no quote checks", () => {
    expect(citationChecks({ result: {} })).toBeNull();
    expect(citationChecks({ result: undefined })).toBeNull();
    expect(
      citationChecks({ result: { citation_verification: [] } }),
    ).toBeNull();
    expect(
      citationChecks({ result: { citation_verification: [{ page: 2 }] } }),
    ).toBeNull();
  });

  it("counts verified and problem citations with their locators", () => {
    const summary = citationChecks({
      result: {
        citation_verification: [
          {
            path: "/facts/0",
            source_document_id: "d1",
            page: 4,
            status: "verified",
          },
          {
            index: 1,
            source_document_id: "d1",
            page: 7,
            status: "mismatch",
            found_on_pages: [9, 10],
          },
          {
            index: 2,
            source_document_id: "d2",
            chunk_index: 3,
            status: "chunk_not_found",
          },
        ],
      },
    });
    expect(summary).toMatchObject({ verified: 1, problems: 2 });
    expect(
      summary?.checks.map((c) => [read(c.item), c.locator, c.status]),
    ).toEqual([
      ["Facts 1", "p. 4", "verified"],
      ["Citation 2", "p. 7", "mismatch"],
      ["Citation 3", "§ 3", "chunk_not_found"],
    ]);
    expect(summary?.checks[1].foundOnPages).toEqual([9, 10]);
  });

  it("accepts the checks wrapped in an items list", () => {
    const summary = citationChecks({
      result: {
        citation_verification: {
          items: [{ page: 1, status: "page_not_found" }],
        },
      },
    });
    expect(read(summary?.checks[0].item)).toBe("Citation 1");
    expect(summary?.checks[0].status).toBe("page_not_found");
  });

  it("names items from their pointer, including nested arrays", () => {
    const label = (pointer: string, labels?: Map<string, string>) =>
      read(citationItemLabel(pointer, labels));
    // The parameter's own label names the top-level item when there is one.
    expect(label("/facts/0", new Map([["facts", "Key facts"]]))).toBe(
      "Key facts 1",
    );
    expect(label("/facts/0")).toBe("Facts 1");
    // Identifiers are never singularized: "status" is not "statu".
    expect(label("/status/1")).toBe("Status 2");
    expect(label("/facts/2/sources/0")).toBe("Facts 3 · Sources 1");
    expect(label("/key_entries/1")).toBe("Key Entries 2");
    expect(label("/evidence")).toBe("Evidence");
    expect(label("/matrix/0/1")).toBe("Matrix 1 · Item 2");
    expect(label("/a~1b/0")).toBe("A/b 1");
    expect(label("")).toBeNull();
    expect(label("facts.0")).toBeNull();
  });

  it("shows a snippet of the claim the card displays, with the full text", () => {
    const claim =
      "The contractor shall deliver the first article within ninety days of award notice";
    const summary = citationChecks({
      editable_fields: factsField([
        { claim, quote: "ninety days", source_document_id: "d1", page: 2 },
        { quote: "Short quote.", source_document_id: "d1", page: 3 },
      ]),
      result: {
        citation_verification: {
          items: [
            { path: "/facts/0", page: 2, status: "verified" },
            { path: "/facts/1", page: 3, status: "mismatch" },
            { path: "/facts/5", page: 3, status: "mismatch" },
          ],
        },
      },
    });
    const [first, second, missing] = summary?.checks ?? [];
    expect(read(first.item)).toBe("Facts 1");
    // A message descriptor, resolved at render, so a locale switch relabels it.
    expect(first.item[0]).toMatchObject({
      id: "{name} {position}",
      values: { name: "Facts", position: 1 },
    });
    expect(first.snippet?.endsWith("…")).toBe(true);
    expect(first.snippet?.length).toBeLessThanOrEqual(61);
    expect(claim.startsWith(first.snippet!.slice(0, -1))).toBe(true);
    expect(first.snippetFull).toBe(claim);
    expect(read(second.item)).toBe("Facts 2");
    expect(second).toMatchObject({ snippet: "Short quote.", locator: "p. 3" });
    expect(read(missing.item)).toBe("Facts 6");
    expect(missing.snippet).toBeNull();
  });

  it("never reads a snippet the card does not display", () => {
    const result = {
      citation_verification: [
        { path: "/facts/0", page: 1, status: "verified" },
      ],
    };
    const facts = [{ claim: "Secret claim", source_document_id: "d1" }];
    // Withheld values, or a parameter the card has no field for.
    expect(
      citationChecks({
        result,
        parameters_withheld: true,
        editable_fields: factsField(facts),
      })?.checks[0].snippet,
    ).toBeNull();
    expect(
      citationChecks({ result, editable_fields: null })?.checks[0].snippet,
    ).toBeNull();
    expect(
      citationChecks({ result, editable_fields: factsField("[redacted]") })
        ?.checks[0].snippet,
    ).toBeNull();
  });
});
