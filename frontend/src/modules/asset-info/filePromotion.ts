import { defineSourceText } from "@/lib/i18n";

/** Pure model for the File info page "Convert" section.
 *
 * Mirrors the promotable subset of the backend ingestion classifier
 * (`backend/core/ingestion/categories.py`): document-category files
 * promote into a corpus Document, spreadsheet-category files promote
 * into DataTable(s), and video-category files register a governed Video.
 * MIME type wins; the filename extension is the fallback for
 * missing/generic content types.
 */

export type PromotionTarget = "document" | "datatable" | "video";

export interface FilePromotedAsset {
  kind: string;
  id: string;
  name: string;
  sheet_name?: string | null;
  row_count?: number | null;
  chunk_count?: number | null;
  ingest_status?: string | null;
}

export interface FilePromotionResult {
  target_kind: PromotionTarget;
  status: "created" | "existing" | "pending";
  assets: FilePromotedAsset[];
  job_id?: string | null;
  /** Why a document will not be indexed yet: no search model is connected. */
  indexing_blocked?: string | null;
}

const DOCUMENT_MIMES: ReadonlySet<string> = new Set([
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/msword",
  "application/rtf",
  "application/vnd.oasis.opendocument.text",
  "application/vnd.google-apps.document",
  "application/vnd.google-apps.presentation",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  "application/vnd.ms-powerpoint",
  "text/plain",
  "text/markdown",
  "text/html",
]);

const SPREADSHEET_MIMES: ReadonlySet<string> = new Set([
  "text/csv",
  "text/tab-separated-values",
  "application/vnd.ms-excel",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.ms-excel.sheet.macroenabled.12",
  "application/vnd.oasis.opendocument.spreadsheet",
  "application/vnd.google-apps.spreadsheet",
]);

const VIDEO_MIMES: ReadonlySet<string> = new Set([
  "video/mp4",
  "video/quicktime",
  "video/x-msvideo",
  "video/x-matroska",
  "video/webm",
  "video/mpeg",
]);

const DOCUMENT_EXTENSIONS: ReadonlySet<string> = new Set([
  ".pdf",
  ".docx",
  ".doc",
  ".pptx",
  ".ppt",
  ".rtf",
  ".odt",
  ".txt",
  ".md",
  ".html",
  ".htm",
]);

const SPREADSHEET_EXTENSIONS: ReadonlySet<string> = new Set([
  ".csv",
  ".tsv",
  ".xlsx",
  ".xlsm",
  ".xls",
  ".ods",
]);

const VIDEO_EXTENSIONS: ReadonlySet<string> = new Set([
  ".mp4",
  ".mov",
  ".avi",
  ".mkv",
  ".webm",
  ".mpeg",
  ".mpg",
]);

function extensionOf(filename: string): string {
  const base = filename.split("/").pop() ?? filename;
  const dot = base.lastIndexOf(".");
  if (dot <= 0) return "";
  return base.slice(dot).toLowerCase();
}

/** Returns the semantic asset kind this file can be promoted into, or
 * null when its type has no promotion (images, audio, other). */
export function promotionTarget(
  contentType: string | null | undefined,
  filename: string,
): PromotionTarget | null {
  if (contentType) {
    const mime = contentType.toLowerCase().split(";", 1)[0].trim();
    if (DOCUMENT_MIMES.has(mime)) return "document";
    if (SPREADSHEET_MIMES.has(mime)) return "datatable";
    if (VIDEO_MIMES.has(mime)) return "video";
  }
  const ext = extensionOf(filename);
  if (DOCUMENT_EXTENSIONS.has(ext)) return "document";
  if (SPREADSHEET_EXTENSIONS.has(ext)) return "datatable";
  if (VIDEO_EXTENSIONS.has(ext)) return "video";
  return null;
}

export function promotionActionLabel(target: PromotionTarget): string {
  if (target === "document") {
    return defineSourceText("Create document from this file");
  }
  if (target === "video") {
    return defineSourceText("Create video from this file");
  }
  return defineSourceText("Create data table(s) from this file");
}

export function promotionDescription(target: PromotionTarget): string {
  if (target === "document") {
    return defineSourceText(
      "Ingest this file into the project corpus as a searchable document with extracted text and chunks.",
    );
  }
  if (target === "video") {
    return defineSourceText(
      "Register this media as a governed video with a time-addressed workspace for transcript and annotations.",
    );
  }
  return defineSourceText(
    "Parse this file into queryable data tables — one table per worksheet for workbooks.",
  );
}

export function promotionResultSummary(result: FilePromotionResult): string {
  const resultLabel =
    result.target_kind === "document"
      ? defineSourceText("document")
      : result.target_kind === "video"
        ? defineSourceText("video")
        : defineSourceText(
            "{count, plural, one {data table} other {# data tables}}",
            { count: result.assets.length },
          );
  return result.status === "existing"
    ? defineSourceText(
        "This file was already converted. Linked {resultLabel}:",
        { resultLabel },
      )
    : defineSourceText("Created {resultLabel}:", { resultLabel });
}

/** One-line descriptor for a promoted asset row (sheet, rows, chunks). */
export function promotedAssetDetail(asset: FilePromotedAsset): string | null {
  const parts: string[] = [];
  if (asset.sheet_name) parts.push(`sheet ${asset.sheet_name}`);
  if (typeof asset.row_count === "number") {
    parts.push(`${asset.row_count} ${asset.row_count === 1 ? "row" : "rows"}`);
  }
  if (typeof asset.chunk_count === "number" && asset.chunk_count > 0) {
    parts.push(
      `${asset.chunk_count} ${asset.chunk_count === 1 ? "chunk" : "chunks"}`,
    );
  }
  if (asset.ingest_status === "pending_embedding") {
    parts.push("embedding pending");
  }
  return parts.length > 0 ? parts.join(" · ") : null;
}

export function promotedAssetPath(
  projectId: string,
  asset: FilePromotedAsset,
): string {
  if (asset.kind === "document") {
    return `/projects/${projectId}/documents/${asset.id}`;
  }
  if (asset.kind === "video") {
    return `/projects/${projectId}/videos/${asset.id}`;
  }
  return `/projects/${projectId}/tables/${asset.id}`;
}
