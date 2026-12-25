/** Asset reads shared by App Workspace and `client.assets(projectId)`. */

import type {
  BinaryTransport,
  Query,
  ReadTransport,
  UploadTransport,
} from "./transport.js";

import {
  AssetRequestError,
  integer,
  invalid,
  options,
  uuid,
} from "./asset_validation.js";
import { createVideoReads } from "./video_reads.js";

export { AssetRequestError };

/** Asset kinds are path segments, so they may not introduce one. */
const SAFE_KIND_PATTERN = /^[a-z][a-z0-9_-]{0,63}$/;

export type * from "./asset_types.js";
import type {
  LineageOptions,
  CitationsOptions,
  SearchAssetsOptions,
  PreviewTableOptions,
  DocumentPage,
  VerifyQuoteInput,
  QuoteVerification,
  DocumentUploadResult,
} from "./asset_types.js";
import { createFileUploads } from "./file_uploads.js";
export type { FileUploadOptions, FileUploadSession } from "./file_uploads.js";

/** Longest quote the server accepts, in characters. */
export const MAX_QUOTE_CHARS = 4000;

/** A byte-valued read. `null` where the asset simply has none. */
export interface BinaryAsset {
  buffer: ArrayBuffer;
  contentType: string;
}

function kind(value: unknown, name: string): string {
  if (typeof value !== "string" || !SAFE_KIND_PATTERN.test(value))
    invalid(`${name} is not a valid asset kind.`);
  return value as string;
}

function text(value: unknown, name: string, max: number): string {
  if (typeof value !== "string" || value.length > max)
    invalid(`${name} must be a string of at most ${max} characters.`);
  return value as string;
}

function pageNumber(value: unknown, name: string): number {
  if (!Number.isInteger(value) || (value as number) < 1)
    invalid(`${name} must be a positive integer.`);
  return value as number;
}

function uploadFilename(file: Blob, value: unknown): string {
  const named = value ?? (file as Blob & { name?: string }).name;
  // A multipart part needs a filename to arrive as a file; this is the
  // name the server gives a nameless one.
  return typeof named === "string" && named.trim() ? named : "attachment.bin";
}

function optionalBoolean(value: unknown, name: string): boolean | undefined {
  if (value == null) return undefined;
  if (typeof value !== "boolean") invalid(`${name} must be a boolean.`);
  return value as boolean;
}

function stringList(value: unknown, name: string): string[] {
  if (value == null) return [];
  if (!Array.isArray(value)) invalid(`${name} must be an array of strings.`);
  return value.map((item) => {
    if (typeof item !== "string")
      invalid(`${name} must be an array of strings.`);
    return item;
  });
}

/**
 * Avatars are stored as opaque bytes with no recorded media type, so the
 * type is read off the leading bytes. Without this the sandbox hands the app
 * a Blob URL the browser refuses to render as an image.
 */
export function sniffImageContentType(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  if (
    bytes.length >= 8 &&
    bytes[0] === 0x89 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x4e &&
    bytes[3] === 0x47
  )
    return "image/png";
  if (
    bytes.length >= 3 &&
    bytes[0] === 0xff &&
    bytes[1] === 0xd8 &&
    bytes[2] === 0xff
  )
    return "image/jpeg";
  // RIFF/WEBP offsets are absolute, so they are read before any trimming;
  // only the SVG probe tolerates leading whitespace, because XML may.
  const head = new TextDecoder().decode(bytes.slice(0, 64));
  if (head.startsWith("GIF8")) return "image/gif";
  if (head.startsWith("RIFF") && head.slice(8, 12) === "WEBP")
    return "image/webp";
  if (head.includes("<svg")) return "image/svg+xml";
  return "application/octet-stream";
}

export function createAssetReads(
  transport: ReadTransport & BinaryTransport & UploadTransport,
  projectId: string,
) {
  if (typeof projectId !== "string" || !projectId)
    invalid("projectId is required.");
  const scoped = (query: Query = {}): Query => ({
    project_id: projectId,
    ...query,
  });
  const assetPath = (assetKind: unknown, assetId: unknown, suffix: string) =>
    `/assets/${kind(assetKind, "kind")}/${encodeURIComponent(
      uuid(assetId, "assetId"),
    )}${suffix}`;

  return {
    async getAssetLineage(
      assetKind: string,
      assetId: string,
      opts: LineageOptions = {},
    ): Promise<unknown> {
      const path = assetPath(assetKind, assetId, "/lineage");
      const o = options(opts, "getAssetLineage", [
        "direction",
        "depth",
        "maxNodes",
        "maxEdges",
        "maxMs",
      ]);
      if (
        o.direction != null &&
        o.direction !== "upstream" &&
        o.direction !== "downstream" &&
        o.direction !== "both"
      ) {
        invalid("direction must be upstream, downstream, or both.");
      }
      return transport.get(
        path,
        scoped({
          ...(o.direction == null ? {} : { direction: o.direction as string }),
          depth: integer(o.depth, "depth", 2, 0, 10),
          max_nodes: integer(o.maxNodes, "maxNodes", 250, 1, 500),
          max_edges: integer(o.maxEdges, "maxEdges", 750, 0, 1_500),
          max_ms: integer(o.maxMs, "maxMs", 1_000, 1, 3_000),
        }),
      );
    },

    async getAssetCitations(
      assetKind: string,
      assetId: string,
      opts: CitationsOptions = {},
    ): Promise<unknown> {
      const path = assetPath(assetKind, assetId, "/citations");
      const o = options(opts, "getAssetCitations", [
        "direction",
        "emitterKind",
        "limit",
        "offset",
      ]);
      if (
        o.direction != null &&
        o.direction !== "incoming" &&
        o.direction !== "outgoing"
      ) {
        invalid("direction must be incoming or outgoing.");
      }
      return transport.get(
        path,
        scoped({
          ...(o.direction == null ? {} : { direction: o.direction as string }),
          ...(o.emitterKind == null
            ? {}
            : { emitter_kind: text(o.emitterKind, "emitterKind", 32) }),
          limit: integer(o.limit, "limit", 100, 1, 500),
          offset: integer(o.offset, "offset", 0, 0, 1_000_000),
        }),
      );
    },

    async getAssetUpstreamEvidence(
      assetKind: string,
      assetId: string,
    ): Promise<unknown> {
      return transport.get(
        assetPath(assetKind, assetId, "/upstream-evidence"),
        scoped(),
      );
    },

    async searchAssets(
      query = "",
      opts: SearchAssetsOptions = {},
    ): Promise<unknown> {
      const o = options(opts, "searchAssets", [
        "kinds",
        "size",
        "offset",
        "includeArchived",
      ]);
      const kinds = stringList(o.kinds, "kinds").map((item) =>
        kind(item, "kinds"),
      );
      const includeArchived = optionalBoolean(
        o.includeArchived,
        "includeArchived",
      );
      return transport.get(
        "/search/assets",
        scoped({
          ...(query ? { q: text(query, "query", 500) } : {}),
          ...(kinds.length ? { kind: kinds } : {}),
          size: integer(o.size, "size", 25, 1, 200),
          from: integer(o.offset, "offset", 0, 0, 1_000_000),
          ...(includeArchived === undefined
            ? {}
            : { include_archived: includeArchived }),
        }),
      );
    },

    async getLiveSourceRow(
      tableId: string,
      keyColumn: string,
      keyValue: string,
    ): Promise<Record<string, string>> {
      const id = uuid(tableId, "tableId");
      if (
        !text(keyColumn, "keyColumn", 256).trim() ||
        !text(keyValue, "keyValue", 1024).trim()
      )
        invalid("A source row key is required.");
      return transport.post(
        `/tables/${encodeURIComponent(id)}/live-source-row`,
        scoped(),
        { key_column: keyColumn, key_value: keyValue },
        { read: true },
      ) as Promise<Record<string, string>>;
    },

    async previewTable(
      tableId: string,
      opts: PreviewTableOptions = {},
    ): Promise<unknown> {
      const id = uuid(tableId, "tableId");
      const o = options(opts, "previewTable", ["limit", "offset", "asOfTransaction"]);
      return transport.get(
        `/tables/${encodeURIComponent(id)}/preview`,
        scoped({
          limit: integer(o.limit, "limit", 20, 1, 100),
          ...(o.offset == null ? {} : { offset: integer(o.offset, "offset", 0, 0, Number.MAX_SAFE_INTEGER) }),
          ...(o.asOfTransaction == null
            ? {}
            : {
                as_of_transaction: uuid(o.asOfTransaction, "asOfTransaction"),
              }),
        }),
      );
    },

    /** `null` when the entity has no avatar, which is the common case. */
    async getEntityAvatar(entityId: string): Promise<BinaryAsset | null> {
      const id = uuid(entityId, "entityId");
      const response = await transport.getBinary(
        `/assets/entity/${encodeURIComponent(id)}/avatar`,
        {},
      );
      if (response.status === 404) return null;
      return {
        buffer: response.buffer,
        contentType: sniffImageContentType(response.buffer),
      };
    },

    async getFileContent(fileId: string): Promise<BinaryAsset> {
      const id = uuid(fileId, "fileId");
      const response = await transport.getBinary(
        `/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(
          id,
        )}/content`,
        {},
      );
      if (response.status === 404) {
        throw new Error("File not found.");
      }
      return {
        buffer: response.buffer,
        contentType: response.contentType || "application/octet-stream",
      };
    },

    ...createVideoReads(transport, projectId),
    ...createFileUploads(transport, projectId),
    promoteFile(fileId: string, opts?: { folderId?: string }) {
      const o = options(opts, "promoteFile", ["folderId"]);
      if (o.folderId !== undefined) uuid(o.folderId, "folderId");
      return transport.post(
        `/projects/${encodeURIComponent(projectId)}/files/${uuid(fileId, "fileId")}/promote`,
        { defer_processing: true },
        {},
        o as { folderId?: string },
      ) as Promise<{
        target_kind: string;
        status: string;
        job_id: string | null;
        assets: {
          kind: string;
          id: string;
          name: string;
          sheet_name?: string | null;
          row_count?: number | null;
          chunk_count?: number | null;
          ingest_status?: string | null;
        }[];
      }>;
    },

    /**
     * Ingest a document (PDF, Word, spreadsheet, text, HTML) into the
     * project: parsed into pages and elements, chunked and indexed. Large
     * files return `status: "queued"` with a `job_id` and finish on a worker.
     */
    async uploadDocument(
      file: Blob,
      opts: { filename?: string } = {},
    ): Promise<DocumentUploadResult> {
      if (typeof Blob === "undefined" || !(file instanceof Blob))
        invalid("uploadDocument requires a file.");
      const o = options(opts, "uploadDocument", ["filename"]);
      return (await transport.upload(
        "/documents/upload",
        file,
        uploadFilename(file, o.filename),
        { project_id: projectId },
      )) as DocumentUploadResult;
    },

    /** One page's text and element offsets. */
    async getDocumentPage(
      documentId: string,
      page: number,
    ): Promise<DocumentPage> {
      const id = uuid(documentId, "documentId");
      return (await transport.get(
        `/documents/${encodeURIComponent(id)}/pages/${pageNumber(page, "page")}`,
        scoped(),
      )) as DocumentPage;
    },

    /**
     * Check that a quote appears verbatim on a page (or chunk) of a document.
     * Whitespace, quote-mark and dash styles, ligatures and line-break
     * hyphenation are normalised; words, numbers and case must match.
     */
    async verifyDocumentQuote(
      documentId: string,
      input: VerifyQuoteInput,
    ): Promise<QuoteVerification> {
      const id = uuid(documentId, "documentId");
      const o = options(input, "verifyDocumentQuote", [
        "quote",
        "pageNumber",
        "chunkIndex",
        "chunkId",
      ]);
      const quote = text(o.quote, "quote", MAX_QUOTE_CHARS);
      if (!quote.trim()) invalid("quote must not be empty.");
      const located = ["pageNumber", "chunkIndex", "chunkId"].filter(
        (key) => o[key] != null,
      );
      if (located.length !== 1)
        invalid("Give exactly one of pageNumber, chunkIndex or chunkId.");
      const body: Record<string, unknown> = { quote };
      if (o.pageNumber != null)
        body.page_number = pageNumber(o.pageNumber, "pageNumber");
      if (o.chunkIndex != null)
        body.chunk_index = integer(
          o.chunkIndex,
          "chunkIndex",
          0,
          0,
          10_000_000,
        );
      if (o.chunkId != null) body.chunk_id = uuid(o.chunkId, "chunkId");
      return (await transport.post(
        `/documents/${encodeURIComponent(id)}/verify-quote`,
        scoped(),
        body,
      )) as QuoteVerification;
    },
  };
}

export type AssetReads = ReturnType<typeof createAssetReads>;
