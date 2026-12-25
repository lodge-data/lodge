import { describe, expect, it } from "vitest";

import { statusTone } from "./operationsRuntimeStatus";

describe("statusTone", () => {
  it.each([
    ["covered", "success"],
    ["in_transit", "info"],
    ["at_risk", "warn"],
    ["stopped", "danger"],
    ["uncovered", "danger"],
    ["pending_approval", "warn"],
    ["succeeded", "success"],
    ["unknown", "muted"],
  ])("maps %s to %s", (status, tone) => {
    expect(statusTone(status)).toBe(tone);
  });
});
