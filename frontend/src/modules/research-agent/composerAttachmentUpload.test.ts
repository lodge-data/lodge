import { describe, expect, it, vi } from "vitest";

import type { AgentProjectAsset } from "./conversationAssetsApi";
import { materializeComposerAttachmentBatch } from "./composerAttachmentUpload";
import type {
  ComposerAttachment,
  FileUploadResponse,
} from "./ResearchViewModel";

describe("materializeComposerAttachmentBatch", () => {
  it("keeps successful files attached when another file fails", async () => {
    const attachments = [
      attachment("one.png"),
      attachment("two.png"),
      attachment("three.png"),
    ];
    const state = new Map(attachments.map((item) => [item.id, item]));
    const uploadFile = vi.fn(async (_projectId: string, file: File) => {
      if (file.name === "two.png") throw new Error("storage unavailable");
      return uploaded(file.name);
    });
    const promoteAsset = vi.fn(
      async (_conversationId: string, file: FileUploadResponse) =>
        promoted(file),
    );

    const result = await materializeComposerAttachmentBatch({
      attachments,
      projectId: "project-1",
      conversationId: "conversation-1",
      updateAttachment: (id, patch) => {
        state.set(id, { ...state.get(id)!, ...patch });
      },
      uploadFile,
      promoteAsset,
    });

    expect(result.failed).toBe(true);
    expect(result.attachments.map((item) => item.displayName)).toEqual([
      "one.png",
      "three.png",
    ]);
    expect(state.get("one.png")?.status).toBe("attached");
    expect(state.get("two.png")?.status).toBe("error");
    expect(state.get("two.png")?.error).toBe(
      "Upload failed: storage unavailable",
    );
    expect(state.get("three.png")?.status).toBe("attached");
    expect(promoteAsset).toHaveBeenCalledTimes(2);
  });

  it("retries promotion without uploading the stored file again", async () => {
    const stored = uploaded("one.png");
    const item = {
      ...attachment("one.png"),
      status: "error" as const,
      uploadedFile: stored,
    };
    let state: ComposerAttachment = item;
    const uploadFile = vi.fn();
    const promoteAsset = vi.fn(async () => promoted(stored));

    const result = await materializeComposerAttachmentBatch({
      attachments: [item],
      projectId: "project-1",
      conversationId: "conversation-1",
      updateAttachment: (_id, patch) => {
        state = { ...state, ...patch };
      },
      uploadFile,
      promoteAsset,
    });

    expect(result.failed).toBe(false);
    expect(uploadFile).not.toHaveBeenCalled();
    expect(promoteAsset).toHaveBeenCalledOnce();
    expect(state.id).toBe("one.png");
    expect(state.status).toBe("attached");
    expect(state.asset?.id).toBe("asset-one.png");
  });

  it("preserves each attachment's local id so post-send cleanup can match it", async () => {
    const item = attachment("client-id-1");
    const patches: Record<string, unknown>[] = [];
    let state: ComposerAttachment = item;

    const result = await materializeComposerAttachmentBatch({
      attachments: [item],
      projectId: "project-1",
      conversationId: "conversation-1",
      updateAttachment: (_id, patch) => {
        patches.push(patch as Record<string, unknown>);
        state = { ...state, ...patch };
      },
      uploadFile: vi.fn(async (_projectId, file) => uploaded(file.name)),
      promoteAsset: vi.fn(async (_convId, file) => promoted(file)),
    });

    expect(result.failed).toBe(false);
    expect(result.attachments[0]?.id).toBe("asset-client-id-1");
    expect(state.id).toBe("client-id-1");
    expect(patches.every((patch) => !("id" in patch))).toBe(true);
  });

  it("re-promotes an already attached file when targeting a different conversation", async () => {
    const stored = uploaded("one.png");
    const item: ComposerAttachment = {
      ...attachment("one.png"),
      status: "attached",
      uploadedFile: stored,
      asset: { ...promoted(stored), conversation_id: "conversation-old" },
    };
    const uploadFile = vi.fn();
    const promoteAsset = vi.fn(async (convId: string, file: FileUploadResponse) => ({
      ...promoted(file),
      id: `asset-${convId}-${file.name}`,
      conversation_id: convId,
    }));

    const result = await materializeComposerAttachmentBatch({
      attachments: [item],
      projectId: "project-1",
      conversationId: "conversation-new",
      updateAttachment: vi.fn(),
      uploadFile,
      promoteAsset,
    });

    expect(result.failed).toBe(false);
    expect(uploadFile).not.toHaveBeenCalled();
    expect(promoteAsset).toHaveBeenCalledWith("conversation-new", stored, item);
    expect(result.attachments[0]?.asset?.conversation_id).toBe("conversation-new");
  });
});

function attachment(name: string): ComposerAttachment {
  return {
    id: name,
    file: new File(["image"], name, { type: "image/png" }),
    displayName: name,
    mimeType: "image/png",
    sizeBytes: 5,
    status: "pending",
    previewUrl: `blob:${name}`,
  };
}

function uploaded(name: string): FileUploadResponse {
  return {
    id: `file-${name}`,
    name,
    filename: name,
    content_type: "image/png",
    size_bytes: 5,
    project_id: "project-1",
    extra_metadata: null,
    has_blob: true,
  };
}

function promoted(file: FileUploadResponse): AgentProjectAsset {
  return {
    id: `asset-${file.name}`,
    project_id: "project-1",
    conversation_id: "conversation-1",
    asset_kind: "file",
    asset_id: file.id,
    display_name: file.name,
    summary: null,
    metadata_json: {
      mime_type: file.content_type,
      size_bytes: file.size_bytes,
    },
  };
}
