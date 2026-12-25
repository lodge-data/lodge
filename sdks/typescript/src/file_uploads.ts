import type { FileRecord } from "./assets.js";
import type { Query, ReadTransport, UploadTransport } from "./transport.js";

/** Reviewed against the public manifest; also used by the native host allowlist. */
// prettier-ignore
export const FILE_UPLOAD_ENDPOINTS = {
  "limits": { "method": "GET", "path": "/projects/{project_id}/files/upload/limits" },
  "create": { "method": "POST", "path": "/projects/{project_id}/files/upload/sessions" },
  "list": { "method": "GET", "path": "/projects/{project_id}/files/upload/sessions" },
  "status": { "method": "GET", "path": "/projects/{project_id}/files/upload/sessions/{session_id}" },
  "checksums": { "method": "GET", "path": "/projects/{project_id}/files/upload/sessions/{session_id}/checksums" },
  "finalize": { "method": "POST", "path": "/projects/{project_id}/files/upload/sessions/{session_id}/finalize" },
  "chunk": { "method": "PUT", "path": "/projects/{project_id}/files/upload/sessions/{session_id}/chunks/{chunk_index}" },
  "cancel": { "method": "DELETE", "path": "/projects/{project_id}/files/upload/sessions/{session_id}" }
} as const;

export function fileUploadRoutePattern(
  name: keyof typeof FILE_UPLOAD_ENDPOINTS,
  project: string,
  uuid: string,
): RegExp {
  return new RegExp(
    "^" +
      FILE_UPLOAD_ENDPOINTS[name].path.replace(
        /\{(\w+)\}/g,
        (_, key: string) => {
          if (key === "project_id") return project;
          if (key === "session_id") return uuid;
          if (key === "chunk_index") return "[0-9]{1,8}";
          throw new Error("Unknown upload route parameter.");
        },
      ) +
      "$",
    "i",
  );
}

export interface FileUploadSession {
  id: string;
  status: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  chunk_bytes: number;
  received_bytes: number;
  next_chunk_index: number;
  file_id: string | null;
  phase: string | null;
  processed_bytes: number;
  error_message: string | null;
  expires_at: string | null;
  created_at: string | null;
  completed_file: FileRecord | null;
}

export interface FileUploadOptions {
  filename?: string;
  folderId?: string;
  signal?: AbortSignal;
  resumeSessionId?: string;
  onSession?: (session: FileUploadSession) => void;
  onProgress?: (session: FileUploadSession) => void;
}

export class FileUploadError extends Error {
  readonly sessionId: string;
  constructor(message: string, sessionId: string) {
    super(message);
    this.name = "FileUploadError";
    this.sessionId = sessionId;
  }
}

const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
function sessionId(id: string): string {
  if (!UUID.test(id)) throw new TypeError("Upload session must be a UUID.");
  return id;
}
function transient(error: unknown): boolean {
  const status =
    (error as { status?: number; statusCode?: number })?.status ??
    (error as { statusCode?: number })?.statusCode;
  return (
    error instanceof TypeError ||
    status === 408 ||
    status === 429 ||
    (typeof status === "number" && status >= 500)
  );
}
function wait(ms: number, signal?: AbortSignal): Promise<void> {
  signal?.throwIfAborted();
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(signal!.reason);
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", abort, { once: true });
  });
}
async function digest(part: Blob): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", await part.arrayBuffer());
  return Array.from(new Uint8Array(hash), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
}

/** Shared by embedded apps, the Library and external HTTP clients. */
export function createFileUploads(
  transport: ReadTransport & UploadTransport,
  projectId: string,
) {
  const route = (
    name: keyof typeof FILE_UPLOAD_ENDPOINTS,
    id?: string,
    index?: number,
  ) =>
    FILE_UPLOAD_ENDPOINTS[name].path.replace(/\{(\w+)\}/g, (_, key: string) => {
      if (key === "project_id") return encodeURIComponent(projectId);
      if (key === "session_id") return sessionId(id!);
      if (key === "chunk_index" && Number.isSafeInteger(index) && index! >= 0)
        return String(index);
      throw new Error("Invalid upload route parameter.");
    });
  const path = (id: string) => route("status", id);
  const status = (id: string) =>
    transport.get(path(id), {}) as Promise<FileUploadSession>;
  return {
    getUploadLimits: () =>
      transport.get(route("limits"), {}) as Promise<{
        max_file_bytes: number;
        chunk_bytes: number;
        direct_upload_bytes: number;
        session_ttl_seconds: number;
      }>,
    getFileUpload: status,
    /** The caller's unfinished uploads in this project branch, newest first. */
    listFileUploads: (opts: { limit?: number } = {}) => {
      for (const key of Object.keys(opts))
        if (key !== "limit") throw new TypeError(`Unknown listFileUploads option: ${key}`);
      if (
        opts.limit !== undefined &&
        (!Number.isSafeInteger(opts.limit) || opts.limit < 1 || opts.limit > 50)
      )
        throw new TypeError("limit must be an integer from 1 to 50.");
      return transport.get(
        route("list"),
        opts.limit === undefined ? {} : { limit: opts.limit },
      ) as Promise<FileUploadSession[]>;
    },
    cancelFileUpload: (id: string) => transport.delete(route("cancel", id), {}),
    async uploadFile(
      file: Blob,
      opts: FileUploadOptions = {},
    ): Promise<FileRecord> {
      if (!(file instanceof Blob) || !file.size)
        throw new TypeError("Select a nonempty file.");
      for (const key of Object.keys(opts)) {
        if (
          ![
            "filename",
            "folderId",
            "signal",
            "resumeSessionId",
            "onSession",
            "onProgress",
          ].includes(key)
        )
          throw new TypeError(`Unknown uploadFile option: ${key}`);
      }
      if (opts.folderId && !UUID.test(opts.folderId))
        throw new TypeError("folderId must be a UUID.");
      const signal = opts.signal;
      signal?.throwIfAborted();
      const filename = opts.filename ?? (file as File).name ?? "attachment.bin";
      let current = opts.resumeSessionId
        ? await status(opts.resumeSessionId)
        : ((await transport.post(
            route("create"),
            {},
            {
              filename,
              content_type: file.type || "application/octet-stream",
              size_bytes: file.size,
            },
          )) as FileUploadSession);
      const id = current.id;
      const query: Query = {};
      const notify = () => {
        opts.onProgress?.(current);
      };
      const retry = async <T>(work: () => Promise<T>): Promise<T> => {
        for (let attempt = 0; ; attempt++) {
          signal?.throwIfAborted();
          try {
            return await work();
          } catch (error) {
            if (!transient(error) || attempt >= 4) throw error;
            await wait(500 * 2 ** attempt, signal);
          }
        }
      };
      try {
        opts.onSession?.(current);
        if (
          !Number.isSafeInteger(current.chunk_bytes) ||
          current.chunk_bytes < 1 ||
          current.chunk_bytes > 8 * 1024 * 1024 ||
          !Number.isSafeInteger(current.next_chunk_index) ||
          current.next_chunk_index < 0 ||
          current.received_bytes < 0 ||
          current.received_bytes > file.size
        )
          throw new FileUploadError(
            "Server returned an invalid upload plan.",
            id,
          );
        if (current.size_bytes !== file.size || current.filename !== filename)
          throw new FileUploadError(
            "Selected file does not match this upload.",
            id,
          );
        if (
          opts.resumeSessionId &&
          ["open", "failed"].includes(current.status)
        ) {
          // Verify every stored part. A matching name and size cannot prove
          // that a newly selected file is the file previously uploaded.
          for (let index = 0; index < current.next_chunk_index; index += 8) {
            const hashes = (await retry(() =>
              transport.get(route("checksums", id), {
                offset: index,
                limit: 8,
              }),
            )) as string[];
            const count = Math.min(8, current.next_chunk_index - index);
            if (hashes.length !== count)
              throw new FileUploadError(
                "Stored upload parts are unavailable.",
                id,
              );
            for (let offset = 0; offset < count; offset++) {
              signal?.throwIfAborted();
              const start = (index + offset) * current.chunk_bytes;
              if (
                (await digest(
                  file.slice(start, start + current.chunk_bytes),
                )) !== hashes[offset]
              )
                throw new FileUploadError(
                  "Selected file differs from the stored upload. Start a new upload.",
                  id,
                );
            }
          }
        }
        notify();
        while (
          current.status === "open" &&
          current.received_bytes < file.size
        ) {
          signal?.throwIfAborted();
          const index = current.next_chunk_index;
          const start = index * current.chunk_bytes;
          if (
            start !== current.received_bytes ||
            !Number.isSafeInteger(current.chunk_bytes) ||
            current.chunk_bytes < 1
          )
            throw new FileUploadError(
              "Server returned an invalid upload cursor.",
              id,
            );
          const part = file.slice(start, start + current.chunk_bytes);
          const hash = await digest(part);
          current = (await retry(() =>
            transport.uploadPart(route("chunk", id, index), part, hash),
          )) as FileUploadSession;
          if (
            current.next_chunk_index !== index + 1 ||
            current.received_bytes !== start + part.size
          )
            throw new FileUploadError(
              "Server did not confirm the uploaded part.",
              id,
            );
          notify();
        }
        if (["open", "failed"].includes(current.status)) {
          current = (await retry(() =>
            transport.post(
              route("finalize", id),
              query,
              {},
              { folderId: opts.folderId },
            ),
          )) as FileUploadSession;
        }
        while (["finalizing", "checking", "stalled"].includes(current.status)) {
          notify();
          await wait(2000, signal);
          current = await retry(() => status(id));
        }
        signal?.throwIfAborted();
        notify();
        if (current.status !== "completed" || !current.completed_file)
          throw new FileUploadError(
            current.error_message || `Upload ${current.status}.`,
            id,
          );
        return current.completed_file;
      } catch (error) {
        if (signal?.aborted) {
          // Cancellation is acknowledged by the server. A commit that won
          // the race returns its actual receipt instead of a false abort.
          try {
            await transport.delete(route("cancel", id), {});
          } catch (cancelError) {
            const latest = await status(id);
            if (latest.status === "completed" && latest.completed_file)
              return latest.completed_file;
            throw new FileUploadError(
              `Cancellation could not be confirmed: ${String(cancelError)}`,
              id,
            );
          }
          throw signal.reason;
        }
        if (error instanceof FileUploadError) throw error;
        throw new FileUploadError(
          `${String(error)} Resume this upload using its session ID.`,
          id,
        );
      }
    },
  };
}
