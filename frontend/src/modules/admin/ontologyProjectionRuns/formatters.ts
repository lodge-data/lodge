import { formatNumber } from "@/lib/format";
import type {
  ProjectionRunFunnelMetadata,
  ProjectionRunPurgePreview,
  StageChip,
} from "./types";

/** Adapt the lean list shape (stage -> status, already in stage order) to the
 * chip list StageStrip renders. */
export function stagesFromCompact(
  compact: Record<string, string>,
): StageChip[] {
  return Object.entries(compact).map(([stage, status]) => ({ stage, status }));
}

/** The full funnel dict persisted in a run's metadata_json, when present. */
export function extractFunnelMetadata(
  metadata: Record<string, unknown>,
): ProjectionRunFunnelMetadata | null {
  const raw = metadata["funnel"];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  return raw as ProjectionRunFunnelMetadata;
}

export function purgePreviewDescription(
  preview: ProjectionRunPurgePreview,
): string {
  const rows = [
    `Write scope: ${preview.write_scope}`,
    `Relationship contributions: ${formatNumber(preview.counts.relationship_contributions)}`,
    `Canonical relationships: ${formatNumber(preview.counts.canonical_relationships)}`,
    `Property provenance: ${formatNumber(preview.counts.property_provenance)}`,
    `Graph fact proposals superseded: ${formatNumber(
      preview.counts.graph_fact_proposals_superseded,
    )}`,
  ];
  if (preview.counts.graph_fact_proposals_protected) {
    rows.push(
      `Protected manual assertions: ${formatNumber(
        preview.counts.graph_fact_proposals_protected,
      )}`,
    );
  }
  return [...rows, ...preview.warnings].join("\n");
}

export function proposalSummary(proposals: Record<string, number>) {
  const parts = Object.entries(proposals)
    .filter(([, value]) => value > 0)
    .map(([key, value]) => `${humanize(key)} ${formatNumber(value)}`);
  return parts.length > 0 ? parts.join(" · ") : "0";
}

export function sourceHref(item: {
  project_id: string;
  source: { asset_kind: string; asset_id: string };
}): string | null {
  const { asset_kind: kind, asset_id: id } = item.source;
  if (kind === "datatable") return `/projects/${item.project_id}/tables/${id}`;
  if (kind === "document")
    return `/projects/${item.project_id}/documents/${id}`;
  if (kind === "entity") return `/projects/${item.project_id}/entities/${id}`;
  return null;
}

export function shortId(id: string) {
  return id.slice(0, 8);
}

export function shortStage(stage: string) {
  const parts = stage.split("_");
  if (stage === "deterministic_relationship_projection") return "det rel";
  if (stage === "inferred_relationship_projection") return "infer rel";
  if (stage === "profile_consolidation") return "profile";
  if (stage === "review_decisions") return "review";
  if (stage === "stale_cleanup") return "cleanup";
  return parts[0] ?? stage;
}

export function humanize(value: string) {
  return value.replace(/_/g, " ");
}
