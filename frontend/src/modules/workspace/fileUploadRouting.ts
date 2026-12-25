import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import {
  SINGLE_REQUEST_LIMIT_BYTES,
  uploadFileInChunks,
} from "@/modules/workspace/chunkedUpload";
import { defineSourceText } from "@/lib/i18n";
import { announceAINotConfigured } from "@/api/aiNotConfigured";
import { translateApiText } from "@/api/response";
import {
  promotedAssetPath,
  promotionTarget,
  type FilePromotionResult,
  type PromotionTarget,
} from "@/modules/asset-info/filePromotion";

export interface UploadedFileRecord {
  id: string;
  name: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  project_id: string | null;
  extra_metadata: Record<string, unknown> | null;
  has_blob: boolean;
}

export interface FileUploadOutcome {
  file: UploadedFileRecord;
  target: PromotionTarget | null;
  promotion: FilePromotionResult | null;
  destination: string;
  conversionError: string | null;
}

/** Reports bytes the server has acknowledged. The total is the caller's
 *  own ``File.size``, so it is not worth passing back. */
export type UploadProgress = (sentBytes: number, phase?: string) => void;

type UploadFile = (
  projectId: string,
  file: File,
  onProgress?: UploadProgress,
  folderId?: string,
  signal?: AbortSignal,
  resumeSessionId?: string,
) => Promise<UploadedFileRecord>;
type PromoteFile = (
  projectId: string,
  fileId: string,
  folderId?: string,
  signal?: AbortSignal,
) => Promise<FilePromotionResult>;

export function plannedFileDestination(file: File): PromotionTarget | null {
  return promotionTarget(file.type, file.name);
}

export interface UploadAndRouteOptions {
  signal?: AbortSignal;
  folderId?: string;
  resumeSessionId?: string;
  onProgress?: UploadProgress;
  onConverting?: () => void;
  /** Injection seams for tests; production always uses the real routes. */
  uploadFile?: UploadFile;
  promoteFile?: PromoteFile;
}

export async function uploadAndRouteFile(
  projectId: string,
  file: File,
  options: UploadAndRouteOptions = {},
): Promise<FileUploadOutcome> {
  const {
    onProgress,
    uploadFile = uploadProjectFile,
    promoteFile = promoteProjectFile,
  } = options;
  options.signal?.throwIfAborted();
  const uploaded = await uploadFile(
    projectId,
    file,
    onProgress,
    options.folderId,
    options.signal,
    options.resumeSessionId,
  );
  const target = promotionTarget(uploaded.content_type, uploaded.filename);
  const fileDestination = `/projects/${projectId}/files/${uploaded.id}`;
  if (!target) {
    return {
      file: uploaded,
      target: null,
      promotion: null,
      destination: fileDestination,
      conversionError: null,
    };
  }

  try {
    options.onConverting?.();
    const promotion = await promoteFile(
      projectId,
      uploaded.id,
      options.folderId,
      options.signal,
    );
    if (promotion.indexing_blocked) {
      // The document is kept but waits to be indexed. Saying why, with the
      // AI settings action, keeps it from looking stuck.
      announceAINotConfigured(
        translateApiText(promotion.indexing_blocked),
        translateApiText,
      );
    }
    const onlyAsset =
      promotion.assets.length === 1 ? promotion.assets[0] : null;
    return {
      file: uploaded,
      target,
      promotion,
      destination: onlyAsset
        ? promotedAssetPath(projectId, onlyAsset)
        : fileDestination,
      conversionError: null,
    };
  } catch (error) {
    return {
      file: uploaded,
      target,
      promotion: null,
      destination: fileDestination,
      conversionError: options.signal?.aborted
        ? defineSourceText(
            "Conversion cancelled. The uploaded file is available.",
          )
        : error instanceof Error
          ? error.message
          : defineSourceText("Automatic conversion failed"),
    };
  }
}

export async function uploadProjectFile(
  projectId: string,
  file: File,
  onProgress?: UploadProgress,
  folderId?: string,
  signal?: AbortSignal,
  resumeSessionId?: string,
): Promise<UploadedFileRecord> {
  // Anything the proxy would refuse -- or merely strain under -- goes up
  // in chunks instead. The threshold is a size, not a file type: a large
  // video and a large archive hit the same wall.
  if (file.size > SINGLE_REQUEST_LIMIT_BYTES) {
    return uploadFileInChunks(
      projectId,
      file,
      onProgress,
      folderId,
      signal,
      resumeSessionId,
    );
  }
  const form = new FormData();
  form.append("file", file);
  const uploaded = await apiFetch<UploadedFileRecord>(
    `/projects/${projectId}/files/upload`,
    {
      method: "POST",
      body: form,
      headers: libraryFolderHeaders(folderId),
      signal,
    },
  );
  onProgress?.(file.size);
  return uploaded;
}

function promoteProjectFile(
  projectId: string,
  fileId: string,
  folderId?: string,
  signal?: AbortSignal,
): Promise<FilePromotionResult> {
  return apiFetch<FilePromotionResult>(
    `/projects/${projectId}/files/${fileId}/promote?defer_processing=true`,
    { method: "POST", headers: libraryFolderHeaders(folderId), signal },
  );
}
