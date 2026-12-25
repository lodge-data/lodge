import { getDocumentWorkspace } from "@/modules/document-workspaces/api";
import {
  listProjectDocumentChunks,
  type ProjectDocumentChunk,
} from "@/modules/documents/api";
import { formatLocatorBreadcrumb } from "@/modules/workspace/assetLocators";
import type { LocatorEmbedState } from "./locatorEmbedTypes";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export async function loadDocumentWorkspaceAssetPreview(
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  const workspace = await getDocumentWorkspace(assetId);
  return {
    status: "ready",
    title: workspace.name,
    subtitle:
      formatLocatorBreadcrumb("document_workspace", locator) ??
      defineText("Document"),
    text: highlightedTextPreview(workspace.materialized_text ?? "", locator),
  };
}

export async function loadDocumentAssetPreview(
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  const chunks = await listProjectDocumentChunks(assetId);
  const text = chunks.map((chunk) => chunk.content).join("\n\n");
  const preview = documentChunkPreview(chunks, locator);
  return {
    status: "ready",
    title: preview ? preview.label : defineText("Document"),
    subtitle:
      formatLocatorBreadcrumb("document", locator) ??
      defineText("Extracted text"),
    text: preview
      ? highlightedTextPreview(text, locator, preview.text)
      : text.slice(0, 6000),
  };
}

function highlightedTextPreview(
  text: string,
  locator: Record<string, unknown> | null,
  fallbackNeedle?: string,
): string {
  if (!text) return "";
  const start =
    typeof locator?.start_offset === "number" ? locator.start_offset : null;
  const end =
    typeof locator?.end_offset === "number" ? locator.end_offset : null;
  if (start !== null && end !== null && end > start) {
    return textWithMarker(text, start, end);
  }
  if (fallbackNeedle) {
    const index = text.indexOf(fallbackNeedle);
    if (index >= 0)
      return textWithMarker(text, index, index + fallbackNeedle.length);
  }
  const paragraphId =
    typeof locator?.paragraph_id === "number" ? locator.paragraph_id : null;
  if (paragraphId !== null) {
    const paragraphs = text.split(/\n{2,}/);
    let offset = 0;
    for (let index = 0; index < paragraphs.length; index += 1) {
      const paragraph = paragraphs[index];
      if (index === paragraphId) {
        return textWithMarker(text, offset, offset + paragraph.length);
      }
      offset += paragraph.length + 2;
    }
  }
  return text.slice(0, 6000);
}

function textWithMarker(text: string, start: number, end: number): string {
  const safeStart = Math.max(0, Math.min(start, text.length));
  const safeEnd = Math.max(safeStart, Math.min(end, text.length));
  const windowStart = Math.max(0, safeStart - 1600);
  const windowEnd = Math.min(text.length, safeEnd + 1600);
  return [
    windowStart > 0 ? "..." : "",
    text.slice(windowStart, safeStart),
    "\n>>> LOCATED REGION START >>>\n",
    text.slice(safeStart, safeEnd),
    "\n<<< LOCATED REGION END <<<\n",
    text.slice(safeEnd, windowEnd),
    windowEnd < text.length ? "..." : "",
  ].join("");
}

function documentChunkPreview(
  chunks: ProjectDocumentChunk[],
  locator: Record<string, unknown> | null,
): { label: LocalizedText; text: string } | null {
  if (!locator) {
    const first = chunks[0];
    return first
      ? { label: defineText("Document"), text: first.content }
      : null;
  }
  const chunkIndex = locator.chunk_index;
  if (typeof chunkIndex === "number") {
    const chunk = chunks.find((item) => item.chunk_index === chunkIndex);
    return chunk
      ? {
          label: defineText("Chunk {value0}", { value0: chunk.chunk_index }),
          text: chunk.content,
        }
      : null;
  }
  const paragraphId = locator.paragraph_id;
  if (typeof paragraphId === "number") {
    const chunk = chunks.find((item) => item.chunk_index === paragraphId);
    return chunk
      ? {
          label: defineText("Paragraph {value0}", {
            value0: chunk.chunk_index,
          }),
          text: chunk.content,
        }
      : null;
  }
  return null;
}
