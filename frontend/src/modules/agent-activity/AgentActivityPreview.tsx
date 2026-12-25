import { useState } from "react";

import {
  formatActivityValue,
  type ActivityPreviewData,
} from "./AgentActivityPreviewModel";
import { useI18n } from "@/lib/i18n";

export function AgentActivityPreview({
  preview,
}: {
  preview: ActivityPreviewData;
}) {
  if (preview.kind === "text") return <TextPreview preview={preview} />;
  if (preview.kind === "table") return <TablePreview preview={preview} />;
  if (preview.kind === "image") return <ImagePreview preview={preview} />;
  return <ArtifactPreview preview={preview} />;
}

function PreviewHeader({ children }: { children: React.ReactNode }) {
  return (
    <div className="mb-1.5 text-caption font-semibold text-muted-foreground">
      {children}
    </div>
  );
}

function TextPreview({
  preview,
}: {
  preview: Extract<ActivityPreviewData, { kind: "text" }>;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const isLong = preview.text.length > 360;
  const shown =
    expanded || !isLong ? preview.text : `${preview.text.slice(0, 360)}…`;
  const header = !isLong || expanded ? "Output" : "Output preview";
  return (
    <div className="rounded-lg border border-border/50 bg-muted/20 px-3 py-2.5">
      <PreviewHeader>{header}</PreviewHeader>
      {/* break-words: preview text is raw tool output; unbroken tokens
          (JSON, base64, URLs) must wrap instead of forcing a horizontal
          pan inside the preview box. */}
      <div className="max-h-72 overflow-auto whitespace-pre-wrap break-words text-label leading-relaxed text-foreground">
        {shown}
      </div>
      {preview.truncated ? (
        <div className="mt-1.5 text-caption text-muted-foreground">
          {i18nT(
            "Source marked this value as truncated before it reached the activity view.",
          )}
        </div>
      ) : null}
      {isLong ? (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="mt-1.5 text-caption font-medium text-primary hover:underline"
        >
          {expanded ? i18nT("Show less") : i18nT("Show full output")}
        </button>
      ) : null}
    </div>
  );
}

function ImagePreview({
  preview,
}: {
  preview: Extract<ActivityPreviewData, { kind: "image" }>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div>
      <PreviewHeader>
        {preview.images.length > 1 ? i18nT("Rendered pages") : i18nT("Preview")}
      </PreviewHeader>
      <div className="flex flex-wrap gap-2">
        {preview.images.map((image, index) => (
          <figure
            key={`${image.src.slice(0, 24)}-${index}`}
            className="overflow-hidden rounded-lg border border-border/50 bg-gradient-to-b from-muted/40 to-muted/10"
          >
            <img
              src={image.src}
              alt={image.caption ?? i18nT("Rendered preview")}
              loading="lazy"
              className="max-h-64 w-auto max-w-full object-contain"
            />
            {image.caption ? (
              <figcaption className="border-t border-border/50 px-2 py-1 text-caption text-muted-foreground">
                {image.caption}
              </figcaption>
            ) : null}
          </figure>
        ))}
      </div>
    </div>
  );
}

function ArtifactPreview({
  preview,
}: {
  preview: Extract<ActivityPreviewData, { kind: "artifact" }>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded-lg border border-border/50 bg-muted/20 px-3 py-2.5">
      <PreviewHeader>{i18nT("Output")}</PreviewHeader>
      <div className="flex flex-wrap gap-1.5">
        {/* Values are arbitrary tool output (stderr, JSON, file paths). A
            long unbroken token makes the pill's min-content wider than the
            card, so it must be allowed to wrap anywhere; max-w-full keeps
            the pill inside the row even before wrapping kicks in. */}
        {preview.facts.map(([key, value]) => (
          <span
            key={key}
            className="inline-flex min-w-0 max-w-full items-baseline gap-1 rounded-md border border-border/60 bg-background px-2 py-1 text-caption text-foreground"
          >
            <span className="shrink-0 text-muted-foreground">
              {key.replace(/_/g, " ")}
            </span>
            <span className="min-w-0 font-medium wrap-anywhere">
              {formatActivityValue(key, value)}
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}

function TablePreview({
  preview,
}: {
  preview: Extract<ActivityPreviewData, { kind: "table" }>;
}) {
  const { t: i18nT } = useI18n();
  const columns = preview.columns.slice(0, 6);
  const rows = preview.rows.slice(0, 5);
  return (
    <div className="rounded-lg border border-border/50 bg-muted/10 px-3 py-2.5">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <PreviewHeader>{preview.label ?? i18nT("Table preview")}</PreviewHeader>
        {preview.rowCount !== null ? (
          <span className="text-caption font-medium text-muted-foreground">
            {i18nT("{count, plural, one {# row} other {# rows}}", {
              count: preview.rowCount,
            })}
          </span>
        ) : null}
      </div>
      {columns.length > 0 && rows.length > 0 ? (
        <div className="max-h-56 overflow-auto rounded-md border border-border/60">
          <table className="w-full border-collapse text-left text-caption">
            <thead className="sticky top-0 bg-muted text-muted-foreground">
              <tr>
                {columns.map((column) => (
                  <th
                    key={column}
                    className="border-b border-border px-2.5 py-1.5 font-semibold"
                  >
                    {column.replace(/_/g, " ")}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr
                  key={index}
                  className="border-t border-border/50 odd:bg-background even:bg-muted/20"
                >
                  {columns.map((column) => (
                    <td
                      key={column}
                      className="max-w-40 truncate px-2.5 py-1.5 text-foreground"
                    >
                      {formatPreviewCell(row[column])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-md border border-border/60 bg-background px-2.5 py-1.5 text-caption text-muted-foreground">
          {i18nT("No sample rows available.")}
        </div>
      )}
    </div>
  );
}

function formatPreviewCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  if (Array.isArray(value)) {
    const primitives = value.filter(
      (item): item is string | number | boolean =>
        typeof item === "string" ||
        typeof item === "number" ||
        typeof item === "boolean",
    );
    if (primitives.length === value.length) return primitives.join(", ");
    return `${value.length} items`;
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    for (const key of ["name", "title", "display_name", "status"]) {
      const candidate = record[key];
      if (typeof candidate === "string" && candidate.trim()) return candidate;
    }
    return `${Object.keys(record).length} fields`;
  }
  return "";
}
