import { describe, expect, it } from "vitest";

import { runsScheduledPipelines } from "./types";

describe("runsScheduledPipelines", () => {
  it("lets a personal login run its owner's own schedules", () => {
    expect(
      runsScheduledPipelines({ audience: "personal", background_enabled: false }),
    ).toBe(true);
  });

  it("needs the unattended switch for a shared login", () => {
    expect(
      runsScheduledPipelines({ audience: "projects", background_enabled: false }),
    ).toBe(false);
    expect(
      runsScheduledPipelines({ audience: "tenant", background_enabled: true }),
    ).toBe(true);
  });
});
