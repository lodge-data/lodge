import { describe, expect, it } from "vitest";

import { sourceText } from "@/lib/i18n";
import type { ModelRun } from "./api";
import { runDetailText, runPercent, runStepText } from "./runPresentation";

function run(overrides: Partial<ModelRun>): ModelRun {
  return {
    provider: "self_hosted",
    phase: "awaiting_runner",
    status: "provisioning",
    progress: {},
    ...overrides,
  } as ModelRun;
}

const text = (value: ReturnType<typeof runStepText>) =>
  typeof value === "string" ? value : sourceText(value);

describe("runStepText", () => {
  it("names each self-hosted step in plain language", () => {
    expect(text(runStepText(run({})))).toBe("Waiting for a GPU runner");
    expect(text(runStepText(run({ phase: "staging_inputs" })))).toBe(
      "Preparing the video and tables",
    );
    expect(
      text(runStepText(run({ phase: "runner_running", progress: { runner_name: "gym-1" } }))),
    ).toBe("Running on gym-1");
    expect(text(runStepText(run({ phase: "runner_claimed" })))).toBe("Starting on a runner");
    expect(text(runStepText(run({ phase: "runner_completed", status: "running" })))).toBe(
      "Writing results",
    );
    expect(text(runStepText(run({ phase: "runner_completed", status: "succeeded" })))).toBe(
      "Results are ready",
    );
  });

  it("keeps the provider phase for Azure runs", () => {
    expect(text(runStepText(run({ provider: "azure_ml_serverless", phase: "provider_running" })))).toBe(
      "provider_running",
    );
  });
});

describe("runPercent", () => {
  it("reads a self-hosted runner's 0 to 100 percent as given", () => {
    expect(runPercent(run({ progress: { percent: 1 } }))).toBe(1);
    expect(runPercent(run({ progress: { percent: 140 } }))).toBe(100);
    expect(runPercent(run({ progress: {} }))).toBeNull();
  });

  it("keeps the Azure fraction convention", () => {
    expect(runPercent(run({ provider: "azure_ml_serverless", progress: { percent: 0.5 } }))).toBe(50);
  });
});

describe("runDetailText", () => {
  it("shows the runner's own message for self-hosted runs only", () => {
    expect(
      runDetailText(run({ phase: "runner_running", progress: { message: "Tracking players" } })),
    ).toBe("Tracking players");
    expect(runDetailText(run({ progress: { message: "Waiting for a GPU runner" } }))).toBeNull();
    expect(
      runDetailText(run({ provider: "azure_ml_serverless", progress: { message: "x" } })),
    ).toBeNull();
  });
});
