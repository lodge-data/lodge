import type { ContentBlock } from "@/hooks/useResearchStream";
import { defineText, type LocalizedText } from "@/lib/i18n";

export interface DeliveredArtifact {
  assetKind: string;
  assetId: string;
  displayName: LocalizedText;
  filename: string | null;
  sizeBytes: number | null;
  /** In-place revision counter from the deliverable's metadata; 1 = original. */
  version: number | null;
  /** Page count from the render-verify pass, when the artifact was verified. */
  renderedPages: number | null;
}

/** Artifacts the agent delivered in this message (run_python deliver_file),
 * deduped by asset id, so the bubble can close with explicit links. A
 * re-delivery of the same asset later in the message (revise-in-place)
 * replaces the earlier entry so the card shows the latest version. */
export function deliveredArtifactsFromBlocks(
  blocks: ContentBlock[],
): DeliveredArtifact[] {
  const artifacts = new Map<string, DeliveredArtifact>();
  for (const block of blocks) {
    if (block.type !== "tool_result" || block.isError) continue;
    const result = block.result;
    if (result.render_hint !== "artifact_materialized") continue;
    const asset = result.asset;
    if (!asset || typeof asset !== "object" || Array.isArray(asset)) continue;
    const record = asset as Record<string, unknown>;
    const assetId = typeof record.asset_id === "string" ? record.asset_id : "";
    if (!assetId) continue;
    artifacts.set(assetId, {
      assetKind:
        typeof record.asset_kind === "string" ? record.asset_kind : "file",
      assetId,
      displayName:
        (typeof record.display_name === "string" && record.display_name) ||
        (typeof record.filename === "string" && record.filename) ||
        defineText("Delivered file"),
      filename: typeof record.filename === "string" ? record.filename : null,
      sizeBytes:
        typeof record.size_bytes === "number" ? record.size_bytes : null,
      version:
        typeof record.version === "number" && Number.isFinite(record.version)
          ? record.version
          : null,
      renderedPages:
        typeof record.rendered_pages === "number" &&
        Number.isFinite(record.rendered_pages) &&
        record.rendered_pages > 0
          ? record.rendered_pages
          : null,
    });
  }
  return Array.from(artifacts.values());
}
