import { describe, expect, it } from "vitest";

import type { ModelAsset } from "./api";
import {
  isManagedModel,
  lodgeModelRole,
  modelPortfolioGroup,
  modelUseCase,
} from "./modelRole";

function model(releasePolicy: Record<string, unknown>): ModelAsset {
  return { release_policy: releasePolicy } as ModelAsset;
}

describe("lodgeModelRole", () => {
  it("labels the default governed resolution scorer", () => {
    expect(
      lodgeModelRole(model({ resolution_scorer: { default: true } })),
    ).toBe("Default resolution model");
  });

  it("labels the default governed entity encoder", () => {
    expect(lodgeModelRole(model({ entity_encoder: { default: true } }))).toBe(
      "Default entity embedding model",
    );
  });

  it("does not invent a role for ordinary project models", () => {
    expect(lodgeModelRole(model({}))).toBeNull();
  });

  it("presents default resolution models by role and use case", () => {
    const value = model({ resolution_scorer: { default: true } });
    expect(modelUseCase(value)).toBe("Entity resolution");
    expect(modelPortfolioGroup(value)).toBe("Lodge defaults");
  });

  it("presents ordinary models by prediction target", () => {
    const value = {
      ...model({}),
      task_type: "classification",
      target_column: "conference",
    } as ModelAsset;
    expect(modelUseCase(value)).toBe("Classify conference");
    expect(modelPortfolioGroup(value)).toBe("Project models");
  });

  it("recognizes immutable Lodge-managed imports", () => {
    const managed = {
      ...model({}),
      training_spec: { kind: "lodge_managed_import" },
    } as ModelAsset;
    const ordinary = { ...model({}), training_spec: {} } as ModelAsset;
    expect(isManagedModel(managed)).toBe(true);
    expect(isManagedModel(ordinary)).toBe(false);
  });
});

describe("modelUseCase", () => {
  it("names what a video events model does", () => {
    expect(
      modelUseCase({
        release_policy: {},
        task_type: "video_events",
        target_column: null,
      } as unknown as ModelAsset),
    ).toBe("Find events in video");
  });
});
