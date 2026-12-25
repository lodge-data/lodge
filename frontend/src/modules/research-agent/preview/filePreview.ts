/** Client for the in-chat file deliverable preview (backend files.py:
 *  /render -> page images, /workbook -> Univer snapshot, /content -> raw). */

import { browserReadUrl } from "@/api/browserUrls";
import { apiEnvironmentHeaders, apiFetch, BASE_URL } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";


export type PreviewMode =
  | "pages" // pdf / docx / pptx -> rendered page images
  | "workbook" // xlsx / xls / ods -> read-only Univer
  | "table" // csv / tsv -> parsed table
  | "text" // txt / md -> plain text
  | "download"; // anything else -> just a download link

const PAGES_EXT = new Set(["pdf", "docx", "doc", "odt", "rtf", "pptx", "ppt", "odp"]);
const WORKBOOK_EXT = new Set(["xlsx", "xlsm", "xls", "ods"]);
const TABLE_EXT = new Set(["csv", "tsv"]);
const TEXT_EXT = new Set(["txt", "md", "markdown", "json", "log"]);

export function previewModeForFilename(filename: string | null): PreviewMode {
  const ext = (filename || "").toLowerCase().split(".").pop() || "";
  if (PAGES_EXT.has(ext)) return "pages";
  if (WORKBOOK_EXT.has(ext)) return "workbook";
  if (TABLE_EXT.has(ext)) return "table";
  if (TEXT_EXT.has(ext)) return "text";
  return "download";
}

export interface RenderedPages {
  pages: string[];
  total_pages: number;
  truncated: boolean;
}

function filesPath(projectId: string, fileId: string): string {
  return `/projects/${projectId}/files/${fileId}`;
}

export function fetchRenderedPages(
  projectId: string,
  fileId: string,
): Promise<RenderedPages> {
  return apiFetch<RenderedPages>(`${filesPath(projectId, fileId)}/render`);
}

export async function fetchWorkbookSnapshot(
  projectId: string,
  fileId: string,
): Promise<Record<string, unknown>> {
  const data = await apiFetch<{ snapshot?: Record<string, unknown> }>(
    `${filesPath(projectId, fileId)}/workbook`,
  );
  return data.snapshot ?? {};
}

export async function fetchFileText(
  projectId: string,
  fileId: string,
): Promise<string> {
  // Returns raw text, not JSON, so it stays on fetch (apiFetch parses JSON).
  const path = `${filesPath(projectId, fileId)}/content`;
  const res = await fetch(`${BASE_URL}${path}`, {
    credentials: "include",
    headers: apiEnvironmentHeaders(undefined, path),
  });
  if (!res.ok) throw new Error(defineSourceText("Could not load file ({value0}).", { value0: res.status }));
  return res.text();
}

/** Explicit download link; downloading needs export access, viewing only read. */
export function fileDownloadHref(projectId: string, fileId: string): string {
  return browserReadUrl(`${filesPath(projectId, fileId)}/content`, "?download=1");
}

/** In-page view of a viewable file (an image, video or PDF); needs read access. */
export function fileViewHref(projectId: string, fileId: string): string {
  return browserReadUrl(`${filesPath(projectId, fileId)}/content`);
}
