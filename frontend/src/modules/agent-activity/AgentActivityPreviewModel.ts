import { defineSourceText } from "@/lib/i18n";
import { formatBytes } from "@/lib/format";

export type ActivityPreviewData =
  | { kind: "text"; text: string; truncated: boolean }
  | {
      kind: "table";
      label: string | null;
      rowCount: number | null;
      columns: string[];
      rows: Record<string, unknown>[];
    }
  | { kind: "image"; images: Array<{ src: string; caption: string | null }> }
  | { kind: "artifact"; facts: Array<[string, string | number | boolean]> };

const TRIVIAL_STATUS = new Set([
  "ok",
  "started",
  "success",
  "succeeded",
  "done",
  "complete",
  "completed",
  "updated",
  "accepted",
]);

export function isTrivialActivityStatus(value: string): boolean {
  return TRIVIAL_STATUS.has(value.trim().toLowerCase());
}

export function extractActivityPreview(
  result: Record<string, unknown>,
): ActivityPreviewData | null {
  if (result.blocked === true || typeof result.error === "string") return null;
  const image = imageActivityPreview(result);
  if (image) return image;
  const artifact = artifactMaterializedPreview(result);
  if (artifact) return artifact;
  const directText = result.materialized_text ?? result.preview_text;
  if (typeof directText === "string" && directText.trim()) {
    return textActivityPreview(directText, result);
  }
  const workspace = result.workspace;
  if (workspace && typeof workspace === "object" && !Array.isArray(workspace)) {
    const text = (workspace as Record<string, unknown>).materialized_text;
    if (typeof text === "string" && text.trim()) {
      return textActivityPreview(text, workspace as Record<string, unknown>);
    }
  }
  const tablePreview = tableActivityPreview(result);
  if (tablePreview) return tablePreview;

  const facts = Object.entries(result)
    .filter((entry): entry is [string, string | number | boolean] => {
      const [key, value] = entry;
      if (isInternalPreviewKey(key)) return false;
      if (key === "kind" && value === "artifact_summary") return false;
      if (
        key === "status" &&
        typeof value === "string" &&
        isTrivialActivityStatus(value)
      ) {
        return false;
      }
      return ["string", "number", "boolean"].includes(typeof value);
    })
    .slice(0, 8);
  return facts.length > 0 ? { kind: "artifact", facts } : null;
}

function textActivityPreview(
  text: string,
  source: Record<string, unknown>,
): Extract<ActivityPreviewData, { kind: "text" }> {
  return {
    kind: "text",
    text,
    truncated: source.truncated === true || source.preview_truncated === true,
  };
}

function imageActivityPreview(
  result: Record<string, unknown>,
): ActivityPreviewData | null {
  const images: Array<{ src: string; caption: string | null }> = [];
  const pushSrc = (value: unknown, caption: string | null) => {
    const src = imageSource(value);
    if (src && images.length < 6) images.push({ src, caption });
  };
  for (const key of ["page_images", "preview_images", "images", "renders"]) {
    const list = result[key];
    if (Array.isArray(list)) {
      list.forEach((item, index) => {
        if (typeof item === "string") {
          pushSrc(item, list.length > 1 ? `Page ${index + 1}` : null);
        } else if (item && typeof item === "object" && !Array.isArray(item)) {
          const record = item as Record<string, unknown>;
          const caption =
            stringField(record.caption) ??
            stringField(record.label) ??
            (list.length > 1 ? defineSourceText("Page {value0}", { value0: index + 1 }) : null);
          pushSrc(record.src ?? record.url ?? record.data ?? record.image, caption);
        }
      });
    }
  }
  for (const key of ["image", "image_url", "image_base64", "thumbnail", "preview_image"]) {
    pushSrc(result[key], null);
  }
  const asset = result.asset;
  if (asset && typeof asset === "object" && !Array.isArray(asset)) {
    const record = asset as Record<string, unknown>;
    const contentType = stringField(record.content_type);
    if (contentType?.startsWith("image/")) {
      pushSrc(record.url ?? record.src ?? record.data_url, stringField(record.display_name));
    }
  }
  return images.length > 0 ? { kind: "image", images } : null;
}

function imageSource(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith("data:image/")) return trimmed;
  if (/^https?:\/\//.test(trimmed) || trimmed.startsWith("/")) return trimmed;
  if (/^[A-Za-z0-9+/=\s]+$/.test(trimmed) && trimmed.length > 64) {
    return `data:image/png;base64,${trimmed.replace(/\s+/g, "")}`;
  }
  return null;
}

function artifactMaterializedPreview(
  result: Record<string, unknown>,
): ActivityPreviewData | null {
  if (result.render_hint !== "artifact_materialized") return null;
  const asset = result.asset;
  if (!asset || typeof asset !== "object" || Array.isArray(asset)) return null;
  const record = asset as Record<string, unknown>;
  const facts: Array<[string, string | number | boolean]> = [];
  for (const key of ["display_name", "filename", "content_type", "size_bytes", "version"]) {
    const value = record[key];
    if (key === "version" && value === 1) continue;
    if (["string", "number", "boolean"].includes(typeof value)) {
      facts.push([key, value as string | number | boolean]);
    }
  }
  return facts.length > 0 ? { kind: "artifact", facts } : null;
}

const INTERNAL_PREVIEW_KEYS = new Set([
  "active_tab_id",
  "blob",
  "blocked",
  "command",
  "content_base64",
  "data",
  "image",
  "image_base64",
  "image_url",
  "images",
  "message",
  "page_images",
  "payload",
  "preview_image",
  "preview_images",
  "preview_text",
  "project_id",
  "provenance",
  "provenance_records",
  "render_hint",
  "renders",
  "result",
  "rows",
  "sample_rows",
  "source_refs",
  "tenant_id",
  "thumbnail",
  "workspace",
]);

function isInternalPreviewKey(key: string): boolean {
  if (key.startsWith("_") || key.endsWith("_id") || key.endsWith("_ids")) {
    return true;
  }
  return INTERNAL_PREVIEW_KEYS.has(key);
}

function tableActivityPreview(result: Record<string, unknown>): ActivityPreviewData | null {
  const collection = rowCollectionPreview(result);
  const rows = collection?.rows ?? null;
  const columns = columnPreview(
    collection?.label === null ? result.columns : undefined,
    rows,
  );
  const rowCount = collection?.rowCount ?? null;
  if (!rows && columns.length === 0 && rowCount === null) return null;
  return {
    kind: "table",
    label: collection?.label ?? null,
    rowCount,
    columns,
    rows: rows ?? [],
  };
}

type RowCollectionPreview = {
  label: string | null;
  rowCount: number;
  rows: Record<string, unknown>[];
};

function rowCollectionPreview(
  result: Record<string, unknown>,
): RowCollectionPreview | null {
  for (const key of ["rows", "sample_rows"] as const) {
    const value = result[key];
    const rows = rowPreview(value);
    if (!Array.isArray(value) || (!rows && value.length > 0)) continue;
    return {
      label: null,
      rowCount:
        typeof result.row_count === "number" ? result.row_count : value.length,
      rows: rows ?? [],
    };
  }
  if (typeof result.row_count === "number" || Array.isArray(result.columns)) {
    return {
      label: null,
      rowCount:
        typeof result.row_count === "number" ? result.row_count : 0,
      rows: [],
    };
  }

  const collections = Object.entries(result).filter(
    ([key, value]) =>
      !isInternalPreviewKey(key) &&
      Array.isArray(value) &&
      (rowPreview(value) !== null ||
        (value.length === 0 && typeof result.count === "number")),
  );
  if (collections.length === 0) return null;

  const [key, value] = collections[0];
  const rows = rowPreview(value);
  if (!Array.isArray(value) || (!rows && value.length > 0)) return null;
  const namedCount =
    result[`${key}_count`] ??
    (key.endsWith("s") ? result[`${key.slice(0, -1)}_count`] : undefined);
  return {
    label: humanizeCollectionLabel(key),
    rowCount:
      typeof namedCount === "number"
        ? namedCount
        : collections.length === 1 && typeof result.count === "number"
          ? result.count
          : value.length,
    rows: rows ?? [],
  };
}

function humanizeCollectionLabel(key: string): string {
  const label = key.replace(/_/g, " ").trim();
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function rowPreview(value: unknown): Record<string, unknown>[] | null {
  if (!Array.isArray(value)) return null;
  const rows = value
    .filter(
      (item): item is Record<string, unknown> =>
        Boolean(item) && typeof item === "object" && !Array.isArray(item),
    )
    .map((item) =>
      Object.fromEntries(
        Object.entries(item).filter(([key]) => !isInternalPreviewKey(key)),
      ),
    )
    .slice(0, 5);
  return rows.length > 0 ? rows : null;
}

function columnPreview(
  value: unknown,
  rows: Record<string, unknown>[] | null,
): string[] {
  if (Array.isArray(value)) {
    const columns = value.filter(
      (item): item is string =>
        typeof item === "string" &&
        item.trim().length > 0 &&
        !isInternalPreviewKey(item),
    );
    if (columns.length > 0) return columns.slice(0, 8);
  }
  if (!rows?.length) return [];
  return Object.keys(rows[0]).slice(0, 8);
}

export function formatActivityValue(
  key: string,
  value: string | number | boolean,
): string {
  if (typeof value === "number" && key.endsWith("bytes")) {
    return formatBytes(value);
  }
  return String(value);
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}
