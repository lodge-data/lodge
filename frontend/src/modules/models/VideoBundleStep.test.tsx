import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelBundleJob } from "./bundleJobs";
import { BundleProgressStatus } from "./VideoBundleStep";

function job(overrides: Partial<ModelBundleJob>): ModelBundleJob {
  return {
    id: "j1",
    model_id: "m1",
    operation: "register_file",
    status: "running",
    phase: "Checking the bundle",
    bytes_done: 0,
    bytes_total: null,
    cancel_requested: false,
    error: null,
    model_version: null,
    source_revision: null,
    created_at: "2026-11-15T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

describe("BundleProgressStatus", () => {
  it("shows the upload, then the check with a way to stop it", () => {
    const uploading = renderToStaticMarkup(
      <BundleProgressStatus
        progress={{ stage: "upload", percent: 42 }}
        onCancel={vi.fn()}
      />,
    );
    const checking = renderToStaticMarkup(
      <BundleProgressStatus
        progress={{
          stage: "register",
          job: job({ bytes_done: 1, bytes_total: 4 }),
        }}
        onCancel={vi.fn()}
      />,
    );

    expect(uploading).toContain("Uploading the bundle… 42%");
    expect(uploading).not.toContain("bundle-job-cancel");
    expect(checking).toContain("Checking and storing the bundle… 25%");
    expect(checking).toContain("bundle-job-cancel");
  });

  it("says a queued check is waiting, and a stopping one cannot be stopped twice", () => {
    const queued = renderToStaticMarkup(
      <BundleProgressStatus
        progress={{ stage: "register", job: job({ status: "queued" }) }}
      />,
    );
    const stopping = renderToStaticMarkup(
      <BundleProgressStatus
        progress={{ stage: "register", job: job({ cancel_requested: true }) }}
        onCancel={vi.fn()}
      />,
    );

    expect(queued).toContain("Waiting to check the bundle…");
    expect(stopping).toContain("Stopping…");
    expect(stopping).toMatch(/<button[^>]*disabled/);
  });
});
