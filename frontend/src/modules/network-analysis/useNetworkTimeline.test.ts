import { describe, expect, it } from "vitest";

import type { GraphEdge } from "./types";
import { collectTimeline } from "./useNetworkTimeline";

const JULY_2020 = Date.UTC(2020, 6, 1) / 1000;
const JULY_2021 = Date.UTC(2021, 6, 1) / 1000;
const JUNE_2022 = Date.UTC(2022, 5, 30) / 1000;

function edge(
  id: string,
  validFrom: number | null,
  validTo: number | null,
): GraphEdge {
  return {
    id,
    source: `${id}-source`,
    target: `${id}-target`,
    relationship_type: "affiliated_with",
    valid_from: validFrom,
    valid_to: validTo,
  };
}

describe("collectTimeline", () => {
  it("derives the domain and counts edges active at the selected instant", () => {
    const result = collectTimeline(
      null,
      [
        edge("a", JULY_2020, JULY_2021),
        edge("b", JULY_2021, JUNE_2022),
        edge("timeless", null, null),
      ],
      JULY_2021,
    );

    expect(result.validTimeDomain).toEqual([JULY_2020, JUNE_2022]);
    expect(result.totalTimedEdgeCount).toBe(2);
    expect(result.activeEdgeCount).toBe(2);
  });

  it("counts every timed edge in all-time mode", () => {
    const result = collectTimeline(
      null,
      [
        edge("a", JULY_2020, JULY_2021),
        edge("b", JULY_2021, JUNE_2022),
      ],
      null,
    );

    expect(result.activeEdgeCount).toBe(2);
  });
});
