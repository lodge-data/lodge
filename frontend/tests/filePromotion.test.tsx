import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { FilePromoteSection } from "@/modules/asset-info/FilePromoteSection";
import {
  promotedAssetDetail,
  promotedAssetPath,
  promotionActionLabel,
  promotionResultSummary,
  promotionTarget,
  type FilePromotionResult,
} from "@/modules/asset-info/filePromotion";

describe("promotionTarget", () => {
  it("maps document-category files to a corpus document promotion", () => {
    expect(
      promotionTarget(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "report.docx",
      ),
    ).toBe("document");
    expect(promotionTarget("application/pdf", "paper.pdf")).toBe("document");
    expect(promotionTarget("text/plain", "notes.txt")).toBe("document");
    expect(promotionTarget("text/markdown", "readme.md")).toBe("document");
  });

  it("maps spreadsheet-category files to a datatable promotion", () => {
    expect(promotionTarget("text/csv", "rows.csv")).toBe("datatable");
    expect(
      promotionTarget(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "book.xlsx",
      ),
    ).toBe("datatable");
  });

  it("maps video files to a governed video promotion", () => {
    expect(promotionTarget("video/mp4", "briefing.mp4")).toBe("video");
    expect(promotionTarget("video/webm", "briefing.webm")).toBe("video");
    expect(promotionTarget("application/octet-stream", "briefing.mov")).toBe(
      "video",
    );
  });

  it("falls back to the filename extension for generic content types", () => {
    expect(promotionTarget("application/octet-stream", "report.docx")).toBe(
      "document",
    );
    expect(promotionTarget(null, "book.xlsx")).toBe("datatable");
    expect(promotionTarget("", "readme.md")).toBe("document");
  });

  it("prefers the MIME type over a misleading extension", () => {
    expect(promotionTarget("text/csv", "export.bak")).toBe("datatable");
  });

  it("returns null for non-promotable types", () => {
    expect(promotionTarget("image/png", "photo.png")).toBeNull();
    expect(promotionTarget("audio/mpeg", "song.mp3")).toBeNull();
    expect(promotionTarget("application/octet-stream", "blob.bin")).toBeNull();
    expect(promotionTarget(null, "no-extension")).toBeNull();
  });
});

describe("promotion labels", () => {
  it("routes promoted assets to their canonical info page", () => {
    expect(
      promotedAssetPath("project-1", {
        kind: "document",
        id: "doc-1",
        name: "Report",
      }),
    ).toBe("/projects/project-1/documents/doc-1");
    expect(
      promotedAssetPath("project-1", {
        kind: "video",
        id: "video-1",
        name: "Briefing",
      }),
    ).toBe("/projects/project-1/videos/video-1");
    expect(
      promotedAssetPath("project-1", {
        kind: "datatable",
        id: "table-1",
        name: "Rows",
      }),
    ).toBe("/projects/project-1/tables/table-1");
  });

  it("labels the action per target kind", () => {
    expect(promotionActionLabel("document")).toBe(
      "Create document from this file",
    );
    expect(promotionActionLabel("datatable")).toBe(
      "Create data table(s) from this file",
    );
    expect(promotionActionLabel("video")).toBe("Create video from this file");
  });

  it("summarizes created vs existing results", () => {
    const created: FilePromotionResult = {
      target_kind: "datatable",
      status: "created",
      assets: [
        { kind: "datatable", id: "a", name: "Alpha" },
        { kind: "datatable", id: "b", name: "Beta" },
      ],
    };
    expect(promotionResultSummary(created)).toBe("Created 2 data tables:");
    const existing: FilePromotionResult = {
      target_kind: "document",
      status: "existing",
      assets: [{ kind: "document", id: "d", name: "Doc" }],
    };
    expect(promotionResultSummary(existing)).toBe(
      "This file was already converted. Linked document:",
    );
  });

  it("describes promoted assets with sheet, rows, chunks, and pending state", () => {
    expect(
      promotedAssetDetail({
        kind: "datatable",
        id: "a",
        name: "Alpha",
        sheet_name: "Alpha",
        row_count: 1,
      }),
    ).toBe("sheet Alpha · 1 row");
    expect(
      promotedAssetDetail({
        kind: "document",
        id: "d",
        name: "Doc",
        chunk_count: 3,
        ingest_status: "pending_embedding",
      }),
    ).toBe("3 chunks · embedding pending");
    expect(
      promotedAssetDetail({ kind: "document", id: "d", name: "Doc" }),
    ).toBeNull();
  });
});

describe("FilePromoteSection", () => {
  const base = {
    projectId: "11111111-1111-4111-8111-111111111111",
    fileId: "22222222-2222-4222-8222-222222222222",
    hasBlob: true,
  };

  it("renders the convert action for a promotable file", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <FilePromoteSection
          {...base}
          contentType="text/csv"
          filename="rows.csv"
        />
      </MemoryRouter>,
    );
    expect(html).toContain("Convert");
    expect(html).toContain("Create data table(s) from this file");
    expect(html).toContain("file-promote-button");
  });

  it("renders nothing for non-promotable files", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <FilePromoteSection
          {...base}
          contentType="image/png"
          filename="photo.png"
        />
      </MemoryRouter>,
    );
    expect(html).toBe("");
  });

  it("renders nothing when the original bytes are not stored", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <FilePromoteSection
          {...base}
          hasBlob={false}
          contentType="text/csv"
          filename="rows.csv"
        />
      </MemoryRouter>,
    );
    expect(html).toBe("");
  });
});
