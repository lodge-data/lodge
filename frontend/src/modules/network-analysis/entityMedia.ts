import { fileContentUrl } from "@/api/browserUrls";
import type { Citation } from "@/modules/lineage/api";

const ENTITY_MEDIA_PROPERTY = "media";

export interface OperationalMediaMetadata {
  caption?: string;
  captured_at?: string;
  source_label?: string;
  source_class?: "observed" | "imported" | "inferred" | "simulated";
  role?: "single" | "before" | "after" | "preview";
  collection_id?: string;
  latitude?: number;
  longitude?: number;
  footprint?: [number, number][];
}

export type EntityMediaKind = "image" | "video" | "document" | "unsupported";

export interface EntityMediaFile {
  id: string;
  name: string;
  filename: string;
  content_type: string;
  content_hash?: string | null;
  extra_metadata?: {
    operational_media?: OperationalMediaMetadata;
  } | null;
}

export function entityMediaCitations(citations: Citation[]): Citation[] {
  return citations.filter(
    (citation) =>
      citation.accessible &&
      citation.other_kind === "file" &&
      citation.edge_type === "evidence_for" &&
      locatorProperty(citation.target_locator) === ENTITY_MEDIA_PROPERTY,
  );
}

export function entityMediaUrl(projectId: string, fileId: string): string {
  return fileContentUrl(projectId, fileId);
}

export function entityMediaKind(file: EntityMediaFile | Citation): EntityMediaKind {
  const contentType = mediaContentType(file);
  if (contentType.startsWith("image/")) return "image";
  if (contentType.startsWith("video/")) return "video";
  if (contentType === "application/pdf") return "document";
  return "unsupported";
}

export function operationalMediaMetadata(
  file: EntityMediaFile | Citation | undefined,
): OperationalMediaMetadata {
  if (file && "other_metadata" in file) {
    const operationalMedia = file.other_metadata?.operational_media;
    return isOperationalMediaMetadata(operationalMedia) ? operationalMedia : {};
  }
  if (file && "extra_metadata" in file) {
    return file.extra_metadata?.operational_media ?? {};
  }
  return {};
}

function isOperationalMediaMetadata(value: unknown): value is OperationalMediaMetadata {
  return value != null && typeof value === "object" && !Array.isArray(value);
}

function locatorProperty(locator: Citation["target_locator"]): string | null {
  if (!locator || typeof locator !== "object" || Array.isArray(locator)) {
    return null;
  }
  const property = (locator as Record<string, unknown>).property;
  return typeof property === "string" ? property.toLowerCase() : null;
}

function mediaContentType(file: EntityMediaFile | Citation): string {
  if ("content_type" in file) return file.content_type.toLowerCase();
  const contentType = file.other_metadata?.content_type;
  return typeof contentType === "string" ? contentType.toLowerCase() : "";
}
