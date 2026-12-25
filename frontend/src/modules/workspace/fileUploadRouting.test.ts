import { describe, expect, it, vi } from "vitest";

import {
  plannedFileDestination,
  uploadAndRouteFile,
  type UploadedFileRecord,
} from "./fileUploadRouting";
import type { FilePromotionResult } from "@/modules/asset-info/filePromotion";

const aiNotConfigured = vi.hoisted(() => ({ announce: vi.fn() }));
vi.mock("@/api/aiNotConfigured", () => ({
  announceAINotConfigured: aiNotConfigured.announce,
}));

function uploaded(
  overrides: Partial<UploadedFileRecord> = {},
): UploadedFileRecord {
  return {
    id: "file-1",
    name: "asset.bin",
    filename: "asset.bin",
    content_type: "application/octet-stream",
    size_bytes: 4,
    project_id: "project-1",
    extra_metadata: null,
    has_blob: true,
    ...overrides,
  };
}

describe("plannedFileDestination", () => {
  it("routes recognized media and keeps unknown formats as Files", () => {
    expect(
      plannedFileDestination(
        new File(["x"], "briefing.mp4", { type: "video/mp4" }),
      ),
    ).toBe("video");
    expect(
      plannedFileDestination(
        new File(["x"], "report.pdf", { type: "application/pdf" }),
      ),
    ).toBe("document");
    expect(
      plannedFileDestination(new File(["x"], "rows.csv", { type: "text/csv" })),
    ).toBe("datatable");
    expect(
      plannedFileDestination(
        new File(["x"], "archive.zip", { type: "application/zip" }),
      ),
    ).toBeNull();
  });
});

describe("uploadAndRouteFile", () => {
  it("retains the uploaded identity when cancellation interrupts conversion", async () => {
    const abort = new AbortController();
    const uploadFile = vi.fn(async () =>
      uploaded({ filename: "rows.csv", content_type: "text/csv" }),
    );
    const result = await uploadAndRouteFile(
      "project-1",
      new File(["rows"], "rows.csv", { type: "text/csv" }),
      {
        signal: abort.signal,
        uploadFile,
        promoteFile: async () => {
          abort.abort();
          throw new DOMException("Aborted", "AbortError");
        },
      },
    );
    expect(uploadFile).toHaveBeenCalledOnce();
    expect(result.file.id).toBe("file-1");
    expect(result.destination).toBe("/projects/project-1/files/file-1");
    expect(result.conversionError).toBe(
      "Conversion cancelled. The uploaded file is available.",
    );
  });
  it("keeps an unrecognized upload as a File without calling promotion", async () => {
    const promote = vi.fn();
    const converting = vi.fn();
    const result = await uploadAndRouteFile(
      "project-1",
      new File(["blob"], "archive.zip", { type: "application/zip" }),
      {
        uploadFile: vi.fn(async () => uploaded()),
        promoteFile: promote,
        onConverting: converting,
      },
    );

    expect(promote).not.toHaveBeenCalled();
    expect(converting).not.toHaveBeenCalled();
    expect(result.target).toBeNull();
    expect(result.destination).toBe("/projects/project-1/files/file-1");
  });

  it("promotes a recognized upload and routes a single semantic asset", async () => {
    const converting = vi.fn();
    const result = await uploadAndRouteFile(
      "project-1",
      new File(["video"], "briefing.mp4", { type: "video/mp4" }),
      {
        uploadFile: vi.fn(async () =>
          uploaded({ filename: "briefing.mp4", content_type: "video/mp4" }),
        ),
        onConverting: converting,
        promoteFile: vi.fn(async (): Promise<FilePromotionResult> => {
          expect(converting).toHaveBeenCalledOnce();
          return {
            target_kind: "video",
            status: "created",
            assets: [{ kind: "video", id: "video-1", name: "Briefing" }],
          };
        }),
      },
    );

    expect(result.target).toBe("video");
    expect(result.destination).toBe("/projects/project-1/videos/video-1");
    expect(result.conversionError).toBeNull();
  });

  it("keeps the File when automatic conversion fails", async () => {
    const result = await uploadAndRouteFile(
      "project-1",
      new File(["rows"], "rows.csv", { type: "text/csv" }),
      {
        uploadFile: vi.fn(async () =>
          uploaded({ filename: "rows.csv", content_type: "text/csv" }),
        ),
        promoteFile: vi.fn(async () => {
          throw new Error("Could not parse sheet");
        }),
      },
    );

    expect(result.target).toBe("datatable");
    expect(result.promotion).toBeNull();
    expect(result.destination).toBe("/projects/project-1/files/file-1");
    expect(result.conversionError).toBe("Could not parse sheet");
  });

  it("keeps the source File destination when a workbook creates several tables", async () => {
    const result = await uploadAndRouteFile(
      "project-1",
      new File(["book"], "book.xlsx", {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      }),
      {
        uploadFile: vi.fn(async () =>
          uploaded({
            filename: "book.xlsx",
            content_type:
              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          }),
        ),
        promoteFile: vi.fn(async (): Promise<FilePromotionResult> => ({
          target_kind: "datatable",
          status: "created",
          assets: [
            { kind: "datatable", id: "table-1", name: "One" },
            { kind: "datatable", id: "table-2", name: "Two" },
          ],
        })),
      },
    );

    expect(result.promotion?.assets).toHaveLength(2);
    expect(result.destination).toBe("/projects/project-1/files/file-1");
  });

  it("says why a document waits to be indexed when no search model is connected", async () => {
    const promoteDocument = (indexing_blocked: string | null) =>
      uploadAndRouteFile(
        "project-1",
        new File(["%PDF"], "brief.pdf", { type: "application/pdf" }),
        {
          uploadFile: vi.fn(async () =>
            uploaded({ filename: "brief.pdf", content_type: "application/pdf" }),
          ),
          promoteFile: vi.fn(async (): Promise<FilePromotionResult> => ({
            target_kind: "document",
            status: "pending",
            assets: [],
            indexing_blocked,
          })),
        },
      );

    await promoteDocument(null);
    expect(aiNotConfigured.announce).not.toHaveBeenCalled();

    await promoteDocument("No search model is connected to this organization yet.");
    expect(aiNotConfigured.announce).toHaveBeenCalledOnce();
    expect(aiNotConfigured.announce.mock.calls[0][0]).toBe(
      "No search model is connected to this organization yet.",
    );
  });
});
