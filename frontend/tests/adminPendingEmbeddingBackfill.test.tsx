import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  PendingEmbeddingBackfillPanel,
} from "@/modules/admin/AdminPendingEmbeddingBackfill";
import {
  backfillPlanReasonLabel,
  backfillResultLabel,
} from "@/modules/admin/AdminPendingEmbeddingBackfillModel";

describe("admin pending embedding backfill panel", () => {
  it("renders the admin controls for planning and queueing skipped document embeddings", () => {
    const html = renderToStaticMarkup(<PendingEmbeddingBackfillPanel />);

    expect(html).toContain("Document embedding backfill");
    expect(html).toContain("Project scope");
    expect(html).toContain("Limit");
    expect(html).toContain("Plan");
    expect(html).toContain("Queue");
    expect(html).toContain("pending-embedding-project");
    expect(html).toContain("pending-embedding-run");
  });

  it("labels queued, cancelled, processed, skipped, and failed rows for operators", () => {
    expect(backfillResultLabel({ document_id: "doc-1", status: "queued" })).toBe(
      "queued",
    );
    expect(
      backfillResultLabel({ document_id: "doc-1", status: "cancelled" }),
    ).toBe("cancelled");
    expect(
      backfillResultLabel({
        document_id: "doc-1",
        status: "processed",
        chunk_count: 7,
      }),
    ).toBe("7 chunks");
    expect(backfillResultLabel({ document_id: "doc-1", status: "skipped" })).toBe(
      "skipped",
    );
    expect(backfillResultLabel({ document_id: "doc-1", status: "failed" })).toBe(
      "failed",
    );
  });

  it("surfaces pending embedding reasons without exposing empty noise", () => {
    expect(
      backfillPlanReasonLabel({
        processing_error: "Embedding provider not configured",
      }),
    ).toBe("Embedding provider not configured");
    expect(backfillPlanReasonLabel({ processing_error: "   " })).toBeNull();
    expect(backfillPlanReasonLabel({})).toBeNull();
  });
});
