import { describe, expect, it } from "vitest";

import { spatialEvidenceSourceLabel } from "./spatialBeliefFormat";
import type { SpatialBeliefEvidence } from "./spatialBeliefTypes";

function evidence(
  source_locator: Record<string, unknown> | null,
): SpatialBeliefEvidence {
  return {
    transform_id: "transform-1",
    claim_fingerprint: "claim-1",
    source_locator,
    observed_at: "2026-08-24T01:00:00Z",
    confidence: 0.9,
    position_m: [1, 2, 3],
    residual_m: 0,
    orientation_residual_degrees: 0,
    included: true,
  };
}

describe("spatialEvidenceSourceLabel", () => {
  it("uses a human evidence identity without rendering its raw locator", () => {
    expect(
      spatialEvidenceSourceLabel(
        evidence({
          kind: "camera_observation",
          identity: { label: "Kitchen camera" },
          observer_entity_id: "sensor-1",
        }),
        0,
      ),
    ).toBe("Kitchen camera");
  });

  it("humanizes the source kind and has a plain fallback", () => {
    expect(
      spatialEvidenceSourceLabel(evidence({ kind: "manual_assertion" }), 0),
    ).toBe(
      "manual assertion",
    );
    expect(spatialEvidenceSourceLabel(evidence(null), 2)).toBe("Observation 3");
  });
});
