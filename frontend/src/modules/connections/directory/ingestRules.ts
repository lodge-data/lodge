import { defineSourceText } from "@/lib/i18n";

export const INGEST_CATEGORIES = [
  "documents",
  "spreadsheets",
  "images",
  "audio",
  "video",
  "other",
] as const;
export type IngestCategory = (typeof INGEST_CATEGORIES)[number];
type Modes = Partial<Record<IngestCategory, string>>;

/** Mirrors the backend's DEFAULT_INGEST_CONFIG: unset means it comes in. */
const DEFAULT_MODES: Record<IngestCategory, string> = {
  documents: "extract",
  spreadsheets: "tables",
  images: "register",
  audio: "register",
  video: "register",
  other: "register",
};

export function categoryName(category: IngestCategory): string {
  return {
    documents: defineSourceText("Documents"),
    spreadsheets: defineSourceText("Spreadsheets"),
    images: defineSourceText("Images"),
    audio: defineSourceText("Audio"),
    video: defineSourceText("Video"),
    other: defineSourceText("Other files"),
  }[category];
}

/** What happens to one kind of file, in words. */
export function modeWords(category: IngestCategory, mode: string): string {
  if (mode === "off")
    return defineSourceText("{value0} are skipped", {
      value0: categoryName(category),
    });
  if (mode === "extract")
    return defineSourceText("{value0} come in as searchable text", {
      value0: categoryName(category),
    });
  if (mode === "tables")
    return defineSourceText("{value0} come in as tables", {
      value0: categoryName(category),
    });
  return defineSourceText("{value0} are kept as the original file", {
    value0: categoryName(category),
  });
}

export interface IngestRules {
  /** Each kind of file and what happens to it, after defaults. */
  base: { category: IngestCategory; mode: string }[];
  /** Nothing comes in unless an exception below turns it on. */
  allOff: boolean;
  /** Drive items whose handling differs. Keys are provider ids. */
  sources: {
    id: string;
    changes: { category: IngestCategory; mode: string }[];
  }[];
  /** Folder paths whose handling differs ("Clients/2024"). */
  folders: {
    path: string;
    changes: { category: IngestCategory; mode: string }[];
  }[];
  /** Whether the login stores any of these settings at all. */
  configured: boolean;
}

function changesOf(
  value: unknown,
): { category: IngestCategory; mode: string }[] {
  if (!value || typeof value !== "object") return [];
  const modes = value as Modes;
  return INGEST_CATEGORIES.filter(
    (category) => typeof modes[category] === "string",
  ).map((category) => ({ category, mode: modes[category] as string }));
}

export function ingestRules(config: Record<string, unknown>): IngestRules {
  const stored = (
    config.ingest && typeof config.ingest === "object" ? config.ingest : {}
  ) as Modes;
  const base = INGEST_CATEGORIES.map((category) => ({
    category,
    mode:
      typeof stored[category] === "string"
        ? (stored[category] as string)
        : DEFAULT_MODES[category],
  }));
  const overrides = (
    config.ingest_overrides && typeof config.ingest_overrides === "object"
      ? config.ingest_overrides
      : {}
  ) as { sources?: Record<string, unknown>; folders?: Record<string, unknown> };
  const sources = Object.entries(overrides.sources ?? {})
    .map(([id, value]) => ({ id, changes: changesOf(value) }))
    .filter((item) => item.changes.length > 0);
  const folders = Object.entries(overrides.folders ?? {})
    .map(([path, value]) => ({ path, changes: changesOf(value) }))
    .filter((item) => item.changes.length > 0);
  return {
    base,
    allOff: base.every((item) => item.mode === "off"),
    sources,
    folders,
    configured:
      Boolean(config.ingest) || sources.length > 0 || folders.length > 0,
  };
}
