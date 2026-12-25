import { describe, expect, it } from "vitest";

import cases from "./driftGroups.cases.json";
import { groupDrift } from "./driftGroups";

describe("groupDrift", () => {
  it.each(cases.cases)("$name", ({ drift, changes }) => {
    expect(groupDrift(drift)).toHaveLength(changes);
  });
});
