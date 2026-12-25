import { describe, expect, it } from "vitest";

import { appendNameGroupReport, type NameGroupReport } from "./nameRulesApi";

function report(offset: number, names: string[]): NameGroupReport {
  return {
    entity_type_name: "basketball_team",
    duplicate_groups: 3,
    total_pairwise: 12,
    listed_groups: names.length,
    offset,
    contract_version: 1,
    groups: names.map((name, index) => ({
      normalized_name: name.toLowerCase(),
      display_name: name,
      record_count: 2,
      pairwise: 1,
      spanning: 1,
      share_of_total: 1 / 12,
      cumulative_share: (offset + index + 1) / 12,
      sample_contexts: [],
      rule_decision: null,
    })),
  };
}

describe("appendNameGroupReport", () => {
  it("appends subsequent ranked pages without duplicating groups", () => {
    const first = report(0, ["Allen", "Point Park"]);
    const second = report(2, ["Point Park", "Asbury"]);

    const combined = appendNameGroupReport(first, second);

    expect(combined.offset).toBe(0);
    expect(combined.listed_groups).toBe(3);
    expect(combined.groups.map((group) => group.display_name)).toEqual([
      "Allen",
      "Point Park",
      "Asbury",
    ]);
  });

  it("replaces the listing when the first page is refreshed", () => {
    expect(
      appendNameGroupReport(report(0, ["Allen"]), report(0, ["Asbury"])),
    ).toEqual(report(0, ["Asbury"]));
  });
});
