import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelAsset, ModelCard, ModelVersion } from "./api";
import { ModelCardWorkbench } from "./ModelCardWorkbench";
import {
  DEFAULT_MODEL_STUDIO_TAB,
  parseModelStudioTab,
} from "./modelStudioTabs";

const model: ModelAsset = {
  id: "model-1",
  project_id: "project-1",
  project_branch_id: null,
  name: "Churn",
  description: null,
  task_type: "classification",
  target_column: "churned",
  entity_key_column: null,
  event_time_column: null,
  input_schema: { columns: [] },
  output_schema: { columns: [] },
  training_spec: {},
  release_policy: {},
  config_version: 1,
  created_at: "2026-08-26T00:00:00Z",
  updated_at: "2026-08-26T00:00:00Z",
};

const version: ModelVersion = {
  id: "version-1",
  model_id: model.id,
  version: 3,
  state: "approved",
  runtime_kind: "sklearn",
  source_kind: "training_run",
  training_run_id: null,
  artifact_sha256: "a",
  artifact_size_bytes: 1,
  manifest_sha256: "m",
  environment_lock_sha256: null,
  metrics_summary: {},
  training_summary: {},
  approval_evaluation_run_id: null,
  approved_at: null,
  created_at: "2026-08-26T00:00:00Z",
};

function card(overrides: Partial<ModelCard>): ModelCard {
  return {
    id: "card-1",
    model_id: model.id,
    model_version_id: null,
    project_id: model.project_id,
    project_branch_id: null,
    revision: 1,
    review_status: "draft",
    risk_rating: "low",
    summary: "Predicts churn.",
    intended_uses: [],
    out_of_scope_uses: [],
    limitations: [],
    ethical_considerations: [],
    owners: [],
    review_notes: null,
    tags: [],
    documentation_markdown: null,
    evidence_snapshot: {
      schema: "v1",
      captured_at: "2026-08-26T00:00:00Z",
      model: {},
      versions: [],
      runs: [],
      releases: [],
      deployments: [],
    },
    hf_metadata: {},
    readme_markdown: "# Churn\n",
    created_by: null,
    approved_by: null,
    approved_at: null,
    created_at: "2026-08-26T00:00:00Z",
    updated_at: "2026-08-26T00:00:00Z",
    ...overrides,
  };
}

describe("model studio tabs", () => {
  it("opens a model on its card", () => {
    expect(DEFAULT_MODEL_STUDIO_TAB).toBe("cards");
  });

  it("accepts only tab ids the studio has", () => {
    expect(parseModelStudioTab("deploy")).toBe("deploy");
    expect(parseModelStudioTab("settings")).toBeNull();
    expect(parseModelStudioTab(null)).toBeNull();
  });
});

describe("ModelCardWorkbench", () => {
  it("reports a failed card read instead of showing a permanent loading state", () => {
    const html = renderToStaticMarkup(
      <ModelCardWorkbench
        model={model}
        versions={[]}
        card={null}
        history={[]}
        error="Saved model content is unavailable"
        onRetry={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    expect(html).toContain('role="alert"');
    expect(html).toContain("Saved model content is unavailable");
    expect(html).toContain("Retry");
    expect(html).not.toContain("Loading model card");
  });

  const versionCard = card({
    id: "card-2",
    model_version_id: version.id,
    review_status: "in_review",
  });

  function render() {
    return renderToStaticMarkup(
      <ModelCardWorkbench
        model={model}
        versions={[version]}
        card={versionCard}
        history={[versionCard, card({ id: "card-1" })]}
        onChanged={vi.fn()}
      />,
    );
  }

  it("scrolls the card and its governance as one region", () => {
    const html = render();
    expect(html).toContain('data-testid="model-card-workbench"');
    // The governance panel used to be a capped strip pinned under the card, covering it.
    expect(html).not.toContain("max-h-48");
  });

  it("names the version each history revision documents", () => {
    const html = render();
    expect(html).toContain("Version 3 · Revision 1");
    expect(html).toContain("Whole model · Revision 1");
    expect(html).toContain('aria-current="true"');
  });
});
