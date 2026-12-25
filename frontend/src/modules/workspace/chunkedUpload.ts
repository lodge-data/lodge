import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import {
  createFileUploads,
  type FileUploadSession,
} from "../../../../sdks/typescript/src/file_uploads";
import type { UploadedFileRecord } from "./fileUploadRouting";

export type UploadSession = FileUploadSession;
export const SINGLE_REQUEST_LIMIT_BYTES = 8 * 1024 * 1024;

/** The Library uses the exact upload implementation exported to apps. */
export async function uploadFileInChunks(
  projectId: string,
  file: File,
  onProgress?: (sentBytes: number, phase?: string) => void,
  folderId?: string,
  signal?: AbortSignal,
  resumeSessionId?: string,
): Promise<UploadedFileRecord> {
  const uploads = createFileUploads(
    {
      get: (path, query) =>
        apiFetch(
          `${path}?${new URLSearchParams(Object.entries(query).map(([key, value]) => [key, String(value)]))}`,
        ),
      post: (path, _query, body, options) =>
        apiFetch(path, {
          method: "POST",
          body: JSON.stringify(body),
          headers: libraryFolderHeaders(options?.folderId),
        }),
      delete: (path) => apiFetch(path, { method: "DELETE" }),
      uploadPart: (path, body, hash) =>
        apiFetch(path, {
          method: "PUT",
          body,
          headers: {
            "Content-Type": "application/octet-stream",
            "X-Lodge-SHA256": hash,
          },
        }),
      upload: () => {
        throw new Error("File uploads use the chunk transport.");
      },
    },
    projectId,
  );
  return (await uploads.uploadFile(file, {
    folderId,
    signal,
    resumeSessionId,
    onProgress: (progress) =>
      onProgress?.(progress.received_bytes, progress.phase ?? undefined),
  })) as UploadedFileRecord;
}
