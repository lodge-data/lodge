export type LineageDirection = "upstream" | "downstream" | "both";
export type CitationDirection = "incoming" | "outgoing";

export interface LineageOptions {
  direction?: LineageDirection;
  depth?: number;
  maxNodes?: number;
  maxEdges?: number;
  maxMs?: number;
}

export interface CitationsOptions {
  direction?: CitationDirection;
  emitterKind?: string;
  limit?: number;
  offset?: number;
}

export interface SearchAssetsOptions {
  kinds?: string[];
  size?: number;
  offset?: number;
  includeArchived?: boolean;
}

export interface PreviewTableOptions {
  limit?: number;
  offset?: number;
  asOfTransaction?: string;
}

/** A playback URL for one audio or video file, as `getMediaUrl` returns it. */
export interface MediaUrl {
  url: string;
  contentType: string;
  expiresAt: string;
}

/**
 * Keyframe thumbnails of one video file, as `getVideoStoryboard` returns it.
 * Tile `i` sits on sheet `floor(i / (columns * rows))`, at column
 * `(i % (columns * rows)) % columns` and row
 * `floor((i % (columns * rows)) / columns)`; `times[i]` is its time in seconds.
 * `overview` names up to `columns * rows` tile indices spread evenly over the
 * whole video; their images sit on one extra sheet, index `sheetCount`, where
 * slot `k` (laid out like any sheet) is the image of tile `overview[k]`.
 */
export type VideoStoryboard =
  | {
      status: "ready";
      tileWidth: number;
      tileHeight: number;
      columns: number;
      rows: number;
      times: number[];
      sheetCount: number;
      overview: number[];
    }
  | { status: "pending" }
  | { status: "unavailable" };

/** A video registered in the project. `source_file_id` is what plays. */
export interface VideoRecord {
  id: string;
  project_id: string;
  name: string;
  source_file_id: string;
  content_type: string;
  size_bytes: number;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  technical_metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

/** A file stored in the project, as `uploadFile` returns it. */
export interface FileRecord {
  id: string;
  name: string;
  filename: string;
  content_type: string;
  size_bytes: number;
}

/** One parsed element's place in a page's text. */
export interface DocumentPageElement {
  element_id: string;
  element_index: number;
  element_type: string;
  start_offset: number;
  end_offset: number;
}

/**
 * One page's text: its parsed elements in order, joined by a blank line.
 * Element offsets index into `text`.
 */
export interface DocumentPage {
  document_id: string;
  page_number: number;
  text: string;
  char_count: number;
  elements: DocumentPageElement[];
}

/**
 * Where a quote was checked: a page, or a chunk by index or id. Give exactly
 * one.
 */
export interface VerifyQuoteInput {
  quote: string;
  pageNumber?: number;
  chunkIndex?: number;
  chunkId?: string;
}

export type QuoteVerificationStatus =
  "verified" | "mismatch" | "page_not_found" | "chunk_not_found";

/**
 * The outcome of a quote check. A mismatch is an ordinary result, not an
 * error; `found_on_pages` lists the pages where the quote does occur.
 */
export interface QuoteVerification {
  status: QuoteVerificationStatus;
  verified: boolean;
  document_id: string;
  page_number: number | null;
  chunk_id: string | null;
  chunk_index: number | null;
  match: {
    source: "page" | "chunk";
    start_offset: number;
    end_offset: number;
    matched_text: string;
    hyphenation: "joined" | "kept";
    element_id?: string | null;
    element_ids?: string[];
    element_start_offset?: number | null;
    element_end_offset?: number | null;
  } | null;
  found_on_pages: number[];
  detail: string | null;
}

/** What `uploadDocument` returns: the ingestion outcome for one file. */
export interface DocumentUploadResult {
  filename: string;
  status: string;
  asset_kind: string | null;
  document_id: string | null;
  file_id: string | null;
  chunk_count: number;
  error: string | null;
  job_id: string | null;
}
