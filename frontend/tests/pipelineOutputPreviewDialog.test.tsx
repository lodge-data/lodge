import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const apiFetchMock = vi.fn();

vi.mock("@/api/client", () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

vi.mock("@/components/ui/dialog", () => ({
  Dialog: ({ children, open }: { children: React.ReactNode; open?: boolean }) =>
    open ? <div data-dialog="true">{children}</div> : null,
  DialogContent: ({ children }: { children: React.ReactNode }) => (
    <div data-dialog-content="true">{children}</div>
  ),
  DialogDescription: ({ children }: { children: React.ReactNode }) => (
    <p>{children}</p>
  ),
  DialogHeader: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  DialogTitle: ({ children }: { children: React.ReactNode }) => (
    <h2>{children}</h2>
  ),
}));

vi.mock("@/modules/spreadsheet/ReadOnlyWorkbookView", () => ({
  ReadOnlyWorkbookView: ({ snapshot }: { snapshot: Record<string, unknown> }) => (
    <div
      data-workbook-preview="true"
      data-workbook-snapshot={JSON.stringify(snapshot)}
    />
  ),
}));

vi.mock("@/modules/document-workspaces/CollaboraEditor", () => ({
  CollaboraEditor: ({
    workspaceId,
    viewOnly,
  }: {
    workspaceId: string;
    viewOnly?: boolean;
  }) => (
    <div
      data-collabora-preview="true"
      data-workspace-id={workspaceId}
      data-view-only={viewOnly ? "true" : "false"}
    />
  ),
}));

vi.mock("@/modules/research-agent/preview/ArtifactPreviewModal", () => ({
  ArtifactPreviewModal: ({
    projectId,
    fileId,
    filename,
    displayName,
  }: {
    projectId: string;
    fileId: string;
    filename: string | null;
    displayName: string;
  }) => (
    <div
      data-artifact-preview="true"
      data-project-id={projectId}
      data-file-id={fileId}
      data-filename={filename ?? ""}
      data-display-name={displayName}
    />
  ),
}));

import { PipelineOutputPreviewDialog } from "@/modules/pipelines/PipelineOutputPreviewDialog";
import { fetchPipelineOutputJsonRows } from "@/modules/pipelines/managedPipelineRunsApi";
import {
  previewablePipelineOutput,
  type PipelineOutputPreview,
} from "@/modules/pipelines/pipelineOutputPreviews";

function renderPreviewDialog(output: PipelineOutputPreview | null): string {
  return renderToStaticMarkup(
    <MemoryRouter>
      <PipelineOutputPreviewDialog
        output={output}
        open
        onOpenChange={vi.fn()}
      />
    </MemoryRouter>,
  );
}

describe("PipelineOutputPreviewDialog", () => {
  it("uses the shared artifact preview for materialized file outputs", () => {
    const preview = previewablePipelineOutput(
      {
        asset_kind: "file",
        asset_id: "file-1",
        materialized: true,
        filename: "risk-pulse.xlsx",
        display_name: "Risk Pulse Workbook",
        content_type:
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      },
      0,
      "project-1",
      "run-1",
      "compile_workbook",
    );

    const html = renderPreviewDialog(preview);

    expect(html).toContain('data-artifact-preview="true"');
    expect(html).toContain('data-project-id="project-1"');
    expect(html).toContain('data-file-id="file-1"');
    expect(html).toContain('data-filename="risk-pulse.xlsx"');
    expect(html).toContain('data-display-name="Risk Pulse Workbook"');
  });

  it("renders materialized datatable rows through the embedded workbook preview", () => {
    const preview = previewablePipelineOutput(
      {
        asset_kind: "datatable",
        asset_id: "table-1",
        materialized: true,
        display_name: "Combined live prices",
        row_count: 2,
        rows: [
          { symbol: "BTC", price: 62968.5 },
          { symbol: "SOL", price: 68.85 },
        ],
      },
      0,
      "project-1",
      "run-1",
      "market_stream_analytics",
    );

    const html = renderPreviewDialog(preview);

    expect(html).toContain('data-workbook-preview="true"');
    expect(html).toContain("BTC");
    expect(html).toContain("SOL");
    expect(html).not.toContain("Showing 100 preview rows");
  });

  it("hydrates materialized datatable previews from the output endpoint when rows are referenced", () => {
    const preview = previewablePipelineOutput(
      {
        asset_kind: "datatable",
        asset_id: "table-1",
        materialized: true,
        display_name: "Stream analytics signals",
        row_count: 500,
        preview_columns: ["entity", "rows_seen"],
      },
      0,
      "project-1",
      "run-1",
      "market_stream_analytics",
    );

    const html = renderPreviewDialog(preview);

    expect(preview?.kind).toBe("table");
    expect(preview?.rows).toEqual([]);
    expect(html).toContain("Loading full table preview");
  });

  it("opens an empty preview for zero-row primitive bundle outputs", () => {
    const preview = previewablePipelineOutput(
      {
        asset_kind: "primitive_asset_bundle",
        role: "ontology_entities",
        row_count: 0,
        rows: [],
      },
      0,
      "project-1",
      "run-1",
      "query_parishes_for_campaign",
    );

    const html = renderPreviewDialog(preview);

    expect(preview?.kind).toBe("table");
    expect(preview?.rowCount).toBe(0);
    expect(html).toContain("No preview rows returned.");
  });

  it("keeps materialized datatables on the workbook path when preview text is present", () => {
    const preview = previewablePipelineOutput(
      {
        asset_kind: "datatable",
        asset_id: "table-1",
        materialized: true,
        display_name: "Mapped ontology rows",
        preview_text: "A summary that must not replace the table preview.",
        row_count: 1,
        rows: [{ entity: "Semaglutide", status: "mapped" }],
      },
      0,
      "project-1",
      "run-1",
      "ontology_mapping",
    );

    const html = renderPreviewDialog(preview);

    expect(preview?.kind).toBe("table");
    expect(html).toContain('data-workbook-preview="true"');
    expect(html).toContain("Semaglutide");
    expect(html).not.toContain("A summary that must not replace the table preview.");
  });

  it("uses the shared document workspace embed for materialized document workspace outputs", () => {
    const preview = previewablePipelineOutput(
      {
        asset_kind: "document_workspace",
        asset_id: "workspace-1",
        materialized: true,
        display_name: "Daily risk brief",
        preview_text: "Executive summary",
      },
      0,
      "project-1",
      "run-1",
      "brief",
    );

    const html = renderPreviewDialog(preview);

    expect(html).toContain('data-collabora-preview="true"');
    expect(html).toContain('data-workspace-id="workspace-1"');
    expect(html).toContain('data-view-only="true"');
    expect(html).not.toContain("Executive summary");
  });

  it("fetches materialized datatable hydration rows from the full output download", async () => {
    apiFetchMock.mockResolvedValueOnce([
      { symbol: "BTC", price: 62968.5 },
      { symbol: "SOL", price: 68.85 },
    ]);

    const rows = await fetchPipelineOutputJsonRows(
      "run-1",
      "market_stream_analytics",
      0,
    );

    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/pipelines/runs/run-1/nodes/market_stream_analytics/outputs/0/download?format=json&inline=true",
    );
    expect(rows).toHaveLength(2);
  });
});
