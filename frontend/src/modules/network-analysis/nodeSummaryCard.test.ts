import { describe, expect, it } from "vitest";

import {
  parseNodeSummaryCardOptions,
  resolveCardHref,
  resolveNodeSummaryCard,
  summaryCardEnabled,
} from "./nodeSummaryCard";

describe("parseNodeSummaryCardOptions", () => {
  it("accepts a bare config as the default", () => {
    const options = parseNodeSummaryCardOptions({
      fields: ["status", "capacity"],
      stats: false,
    });
    expect(options).toEqual({
      default: { fields: ["status", "capacity"], stats: false },
    });
  });

  it("accepts a config set with per-type overrides", () => {
    const options = parseNodeSummaryCardOptions({
      default: { fields: ["status"] },
      by_type: {
        airport: { title_property: "iata_code", image: true },
        garbage: "nope",
      },
    });
    expect(options).toEqual({
      default: { fields: ["status"] },
      by_type: { airport: { title_property: "iata_code", image: true } },
    });
  });

  it("drops links without a destination and non-string fields", () => {
    const options = parseNodeSummaryCardOptions({
      fields: ["ok", 42, ""],
      links: [
        { label: "Open orders", action: "orders" },
        { label: "Dead" },
        { href: "/x" },
      ],
    });
    expect(options).toEqual({
      default: {
        fields: ["ok"],
        links: [{ label: "Open orders", action: "orders", href: undefined }],
      },
    });
  });

  it("keeps an explicitly emptied field list distinct from an absent one", () => {
    // [] = "no fact rows" (the in-place editor removed them all); absent =
    // curated default facts. Collapsing the two would bounce an emptied card
    // back to the curated rows on save.
    expect(parseNodeSummaryCardOptions({ fields: [] })).toEqual({
      default: { fields: [] },
    });
  });

  it("reads a brief request as true or as its options, and drops junk", () => {
    expect(parseNodeSummaryCardOptions({ brief: true })).toEqual({
      default: { brief: {} },
    });
    expect(
      parseNodeSummaryCardOptions({
        brief: { score_property: "cii_score", signal_days: 14, extra: 1 },
      }),
    ).toEqual({ default: { brief: { score_property: "cii_score", signal_days: 14 } } });
    expect(
      parseNodeSummaryCardOptions({ brief: { score_property: "", signal_days: -3 } }),
    ).toEqual({ default: { brief: {} } });
    expect(parseNodeSummaryCardOptions({ brief: "yes" })).toBeNull();
    expect(
      parseNodeSummaryCardOptions({ brief: { glance_properties: ["change_pct", 3, "", "cii_score"] } }),
    ).toEqual({ default: { brief: { glance_properties: ["change_pct", "cii_score"] } } });
  });

  it("parses unknown shapes to null instead of throwing", () => {
    expect(parseNodeSummaryCardOptions("card")).toBeNull();
    expect(parseNodeSummaryCardOptions(["card"])).toBeNull();
    expect(parseNodeSummaryCardOptions({})).toBeNull();
    expect(parseNodeSummaryCardOptions(null)).toBeNull();
  });

  it("reads false as a card turned off, which resolves to no config", () => {
    const off = parseNodeSummaryCardOptions(false);
    expect(off).toEqual({ disabled: true });
    expect(resolveNodeSummaryCard(off, "opportunity")).toBeNull();
    expect(summaryCardEnabled(off)).toBe(false);
    expect(summaryCardEnabled(null)).toBe(true);
  });
});

describe("resolveNodeSummaryCard", () => {
  const options = parseNodeSummaryCardOptions({
    default: { fields: ["status"], stats: false },
    by_type: { airport: { fields: ["iata_code"] } },
  });

  it("merges the type override key-by-key over the default", () => {
    expect(resolveNodeSummaryCard(options, "airport")).toEqual({
      fields: ["iata_code"],
      stats: false,
    });
  });

  it("falls back to the default for unlisted types and unknown type", () => {
    expect(resolveNodeSummaryCard(options, "warehouse")).toEqual({
      fields: ["status"],
      stats: false,
    });
    expect(resolveNodeSummaryCard(options, null)).toEqual({
      fields: ["status"],
      stats: false,
    });
  });

  it("returns null without customization", () => {
    expect(resolveNodeSummaryCard(null, "airport")).toBeNull();
  });
});

describe("resolveCardHref", () => {
  const properties = { order_ref: "A/42", empty: null };

  it("substitutes and URL-encodes id and property placeholders", () => {
    expect(
      resolveCardHref("/pages/orders?entity={id}&ref={order_ref}", "e-1", properties),
    ).toBe("/pages/orders?entity=e-1&ref=A%2F42");
    expect(resolveCardHref("https://example.com/{id}", "e-1", {})).toBe(
      "https://example.com/e-1",
    );
  });

  it("refuses missing properties, bad schemes, and protocol-relative URLs", () => {
    expect(resolveCardHref("/x?ref={missing}", "e-1", properties)).toBeNull();
    expect(resolveCardHref("/x?ref={empty}", "e-1", properties)).toBeNull();
    expect(
      resolveCardHref("java" + "script:alert(1)", "e-1", properties),
    ).toBeNull();
    expect(resolveCardHref("//evil.example/{id}", "e-1", properties)).toBeNull();
  });
});
