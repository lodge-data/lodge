import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelVersion } from "./api";
import { ModelVersionsTable } from "./ModelVersionsTable";

const version: ModelVersion = {
  id: "version-1",
  model_id: "model-1",
  version: 1,
  state: "approved",
  runtime_kind: "approved_custom",
  source_kind: "managed_import",
  training_run_id: null,
  artifact_sha256: "a".repeat(64),
  artifact_size_bytes: 100,
  manifest_sha256: "b".repeat(64),
  environment_lock_sha256: "c".repeat(64),
  metrics_summary: { accuracy: 0.97 },
  training_summary: {},
  approval_evaluation_run_id: null,
  approved_at: "2026-08-29T00:00:00Z",
  created_at: "2026-08-29T00:00:00Z",
};

describe("ModelVersionsTable", () => {
  it("does not expose release authoring controls for managed versions", () => {
    const markup = renderToStaticMarkup(
      <ModelVersionsTable
        modelId="model-1"
        versions={[version]}
        runs={[]}
        releases={[
          {
            id: "release-1",
            model_id: "model-1",
            model_version_id: version.id,
            channel: "production",
            released_at: "2026-08-29T00:00:00Z",
            superseded_at: null,
          },
        ]}
        onVersionChanged={vi.fn()}
        onReleaseCreated={vi.fn()}
      />,
    );
    expect(markup).toContain("Managed by Lodge");
    expect(markup).not.toContain("Release channel");
    expect(markup).not.toContain("Release…");
    expect(markup).not.toContain("model-version-algorithm");
  });

  it("shows the algorithm the runner resolved and the strategy requested", () => {
    const markup = renderToStaticMarkup(
      <ModelVersionsTable
        modelId="model-1"
        versions={[
          {
            ...version,
            source_kind: "training_run",
            training_summary: {
              requested_algorithm: "auto",
              algorithm: "gradient_boosting",
            },
          },
          {
            ...version,
            id: "version-2",
            version: 2,
            source_kind: "training_run",
            training_summary: {
              requested_algorithm: "ridge",
              algorithm: "ridge",
            },
          },
        ]}
        runs={[]}
        releases={[]}
        onVersionChanged={vi.fn()}
        onReleaseCreated={vi.fn()}
      />,
    );
    expect(markup).toContain("gradient_boosting (auto)");
    expect(markup).toMatch(/>ridge<\/span>/);
  });
});
