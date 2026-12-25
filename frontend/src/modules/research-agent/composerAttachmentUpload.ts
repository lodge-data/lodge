import { defineSourceText } from "@/lib/i18n";

import type { ChatAttachmentView } from "./ChatAttachmentCard";
import {
  promoteConversationAsset,
  type AgentProjectAsset,
} from "./conversationAssetsApi";
import {
  assetToAttachment,
  type ComposerAttachment,
  type FileUploadResponse,
} from "./ResearchViewModel";
import { uploadProjectFile } from "@/modules/workspace/fileUploadRouting";

export interface ComposerAttachmentBatchResult {
  attachments: ChatAttachmentView[];
  failed: boolean;
}

type AttachmentPatch = Partial<Omit<ComposerAttachment, "id" | "file">>;

interface MaterializeComposerAttachmentBatchOptions {
  attachments: ComposerAttachment[];
  projectId: string;
  conversationId: string;
  updateAttachment: (id: string, patch: AttachmentPatch) => void;
  uploadFile?: (projectId: string, file: File) => Promise<FileUploadResponse>;
  promoteAsset?: (
    conversationId: string,
    uploaded: FileUploadResponse,
    attachment: ComposerAttachment,
  ) => Promise<AgentProjectAsset>;
}

export async function materializeComposerAttachmentBatch({
  attachments,
  projectId,
  conversationId,
  updateAttachment,
  uploadFile = uploadComposerFile,
  promoteAsset = promoteComposerFile,
}: MaterializeComposerAttachmentBatchOptions): Promise<ComposerAttachmentBatchResult> {
  const materialized: ChatAttachmentView[] = [];
  let failed = false;

  for (const attachment of attachments) {
    if (
      attachment.status === "attached" &&
      attachment.asset &&
      attachment.asset.conversation_id === conversationId
    ) {
      materialized.push({
        ...assetToAttachment(attachment.asset),
        previewUrl: attachment.previewUrl,
      });
      continue;
    }

    updateAttachment(attachment.id, { status: "uploading", error: null });
    let uploaded = attachment.uploadedFile;
    if (!uploaded) {
      try {
        uploaded = await uploadFile(projectId, attachment.file);
        updateAttachment(attachment.id, { uploadedFile: uploaded });
      } catch (cause) {
        failed = true;
        updateAttachment(attachment.id, {
          status: "error",
          error: stageError(defineSourceText("Upload failed"), cause),
        });
        continue;
      }
    }

    try {
      const promoted = await promoteAsset(conversationId, uploaded, attachment);
      const view = {
        ...assetToAttachment(promoted),
        previewUrl: attachment.previewUrl,
      };
      materialized.push(view);
      // Keep the composer attachment's local id intact so post-send cleanup
      // still matches the snapshot captured before upload started.
      updateAttachment(attachment.id, {
        displayName: view.displayName,
        mimeType: view.mimeType,
        sizeBytes: view.sizeBytes,
        error: view.error,
        previewUrl: view.previewUrl,
        asset: view.asset,
        status: "attached",
        uploadedFile: uploaded,
      });
    } catch (cause) {
      failed = true;
      updateAttachment(attachment.id, {
        status: "error",
        error: stageError(
          defineSourceText("Uploaded, but could not attach to this chat"),
          cause,
        ),
        uploadedFile: uploaded,
      });
    }
  }

  return { attachments: materialized, failed };
}

async function uploadComposerFile(
  projectId: string,
  file: File,
): Promise<FileUploadResponse> {
  // Shared with the Library so a large attachment goes up in chunks
  // rather than as one body the reverse proxy refuses. Posting the file
  // directly here is what made a big attachment fail with a bare HTTP
  // 413 the composer could not explain.
  return uploadProjectFile(projectId, file);
}

function promoteComposerFile(
  conversationId: string,
  uploaded: FileUploadResponse,
  attachment: ComposerAttachment,
): Promise<AgentProjectAsset> {
  return promoteConversationAsset(conversationId, {
    asset_kind: "file",
    asset_id: uploaded.id,
    display_name: uploaded.name || uploaded.filename || attachment.file.name,
    summary: defineSourceText("Uploaded chat attachment"),
    metadata_json: {
      source: "research_chat_upload",
      filename: uploaded.filename,
      upload_status: "stored",
      upload_error: null,
      mime_type: attachment.file.type,
      size_bytes: attachment.file.size,
    },
  });
}

function stageError(label: string, cause: unknown): string {
  const detail = cause instanceof Error ? cause.message.trim() : "";
  return detail ? `${label}: ${detail}` : label;
}
