// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import { ProjectionRunInspector } from "./ProjectionRunInspector";
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;
const host = document.createElement("div");
const root = createRoot(host);
const detail = {
  id: "run",
  project_id: "project",
  status: "running",
  trigger_kind: "manual",
  write_scope: "source",
  source: { label: "Source", asset_kind: "document" },
  projector: { label: "Extraction", projector_id: "document-entities" },
  stages: [
    {
      stage: "extract",
      status: "running",
      details: { chunks_processed: 0, total_chunks: 2, entities_seen: 0 },
    },
  ],
  counts: {
    canonical_entities: 0,
    canonical_relationships: 0,
    entity_contributions: 0,
    relationship_contributions: 0,
    property_provenance: 0,
    entity_profiles: 0,
    proposals: {},
  },
  proof: {
    status: "pending",
    checks: [],
    covered_invariant_names: [],
    failed_invariant_names: [],
    missing_invariant_names: [],
  },
  failure_samples: [],
  metadata_json: {},
  started_at: "2026-01-01T00:00:00Z",
  completed_at: null,
};
afterEach(() => {
  act(() => root.render(null));
  setApiFetchTransport(null);
});
function render(reloadNonce: number) {
  return act(async () =>
    root.render(
      <ProjectionRunInspector
        runId="run"
        reloadNonce={reloadNonce}
        onDetail={() => {}}
        onChanged={() => {}}
        onClose={() => {}}
      />,
    ),
  );
}
describe("projection polling", () => {
  it("keeps the current detail mounted during a slow poll and ignores callback identity changes", async () => {
    let complete: ((response: Response) => void) | undefined;
    const request = vi
      .fn()
      .mockResolvedValueOnce(Response.json(detail))
      .mockImplementation(
        () =>
          new Promise<Response>((resolve) => {
            complete = resolve;
          }),
      );
    setApiFetchTransport(request);
    await render(0);
    const progress = document.body.querySelector('[role="status"]');
    expect(progress?.textContent).toContain("0 / 2");
    await render(0);
    expect(request).toHaveBeenCalledTimes(1);
    await render(1);
    expect(request).toHaveBeenCalledTimes(2);
    expect(document.body.querySelector('[role="status"]')).toBe(progress);
    expect(document.body.textContent).not.toContain("Loading projection run");
    await act(async () =>
      complete?.(
        Response.json({
          ...detail,
          stages: [
            {
              ...detail.stages[0],
              details: {
                chunks_processed: 1,
                total_chunks: 2,
                entities_seen: 3,
              },
            },
          ],
        }),
      ),
    );
    expect(document.body.querySelector('[role="status"]')).toBe(progress);
    expect(progress?.textContent).toContain("1 / 2");
  });
});
