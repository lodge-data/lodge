import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelVersion } from "./api";
import { VideoModelVersions } from "./VideoModelVersions";

const candidate: ModelVersion = {
  id: "version-1",
  model_id: "model-1",
  version: 1,
  state: "candidate",
  runtime_kind: "approved_custom",
  source_kind: "uploaded_artifact",
  training_run_id: null,
  artifact_sha256: "a".repeat(64),
  artifact_size_bytes: 3 * 1024 * 1024,
  manifest_sha256: "b".repeat(64),
  environment_lock_sha256: null,
  metrics_summary: {},
  training_summary: {
    bundle: { filename: "possessions.tar.gz", format: "tar.gz", entrypoint: ["python", "-m", "p"] },
  },
  approval_evaluation_run_id: null,
  approved_at: null,
  created_at: "2026-10-15T00:00:00Z",
};

describe("VideoModelVersions", () => {
  it("lists uploaded bundles and offers approval for a candidate", () => {
    const markup = renderToStaticMarkup(
      <VideoModelVersions
        projectId="project-1"
        modelId="model-1"
        versions={[
          candidate,
          {
            ...candidate,
            id: "version-0",
            version: 0,
            state: "approved",
            approval_note: "Checked on three games",
          },
        ]}
        runs={[]}
        onVersionChanged={vi.fn()}
        onEvaluate={vi.fn()}
      />,
    );
    expect(markup).toContain("possessions.tar.gz");
    expect(markup).toMatch(/3(\.0)? MB/);
    expect(markup).toContain("Needs approval");
    expect(markup).toContain("Approve…");
    expect(markup).toContain("Checked on three games");
    expect(markup.match(/Use in pipelines…/g)).toHaveLength(1);
    expect(markup).toContain(".tar.gz,.tgz,.zip");
  });

  it("offers evaluation only for a version whose bundle declares it", () => {
    const evaluable: ModelVersion = {
      ...candidate,
      id: "version-2",
      version: 2,
      input_schema: { inputs: { prediction: "video" }, run_kinds: ["batch_predict", "evaluate"] },
    };
    const markup = renderToStaticMarkup(
      <VideoModelVersions
        projectId="p"
        modelId="m"
        versions={[evaluable, candidate]}
        runs={[]}
        onVersionChanged={vi.fn()}
        onEvaluate={vi.fn()}
      />,
    );
    expect(markup.match(/Evaluate…/g)).toHaveLength(1);
  });

  it("asks for the first bundle when the model has no versions", () => {
    const markup = renderToStaticMarkup(
      <VideoModelVersions
        projectId="p"
        modelId="m"
        versions={[]}
        runs={[]}
        onVersionChanged={vi.fn()}
        onEvaluate={vi.fn()}
      />,
    );
    expect(markup).toContain("Upload the model&#x27;s code bundle to create its first version.");
  });
});
