// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import type { FormEvent } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentProjectAsset } from "./conversationAssetsApi";
import type { FileUploadResponse } from "./ResearchViewModel";

const mocks = vi.hoisted(() => ({
  uploadProjectFile: vi.fn(),
  promoteConversationAsset: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock("@/modules/workspace/fileUploadRouting", () => ({
  uploadProjectFile: mocks.uploadProjectFile,
}));

vi.mock("./conversationAssetsApi", () => ({
  promoteConversationAsset: mocks.promoteConversationAsset,
}));

vi.mock("sonner", () => ({
  toast: { error: mocks.toastError },
}));

import { useResearchComposerController } from "./useResearchComposerController";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

type Controller = ReturnType<typeof useResearchComposerController>;

function fileListOf(...files: File[]): FileList {
  return Object.assign(files, {
    item: (index: number) => files[index] ?? null,
  }) as unknown as FileList;
}

function submitEvent(): FormEvent {
  return { preventDefault: vi.fn() } as unknown as FormEvent;
}

async function mountController(
  startResearch: Parameters<
    typeof useResearchComposerController
  >[0]["startResearch"] = vi.fn(),
) {
  const container = document.createElement("div");
  const root = createRoot(container);
  let latest!: Controller;

  function Harness() {
    latest = useResearchComposerController({
      projectId: "project-1",
      pendingUrlConversationLoad: false,
      activeWorkflowAutomation: false,
      isStreaming: false,
      activeTabContext: null,
      ensureConversation: vi.fn(async () => "conv-1"),
      refreshActiveWorkspace: undefined,
      startResearch,
      clearConversationContext: vi.fn(async () => {}),
      appendSteeringMessage: vi.fn(),
    });
    return null;
  }

  await act(async () => {
    root.render(<Harness />);
  });

  return {
    get current() {
      return latest;
    },
    unmount: async () => {
      await act(async () => {
        root.unmount();
      });
    },
  };
}

describe("useResearchComposerController attachments", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("clears sent attachments from the composer after upload and promotion succeed", async () => {
    const startResearch = vi.fn();
    const uploaded: FileUploadResponse = {
      id: "file-uuid-1",
      name: "lodge-logistics-control-tutorial.zip",
      filename: "lodge-logistics-control-tutorial.zip",
      content_type: "application/zip",
      size_bytes: 694272,
      project_id: "project-1",
      extra_metadata: null,
      has_blob: true,
    };
    const promoted: AgentProjectAsset = {
      id: "server-asset-uuid-1",
      project_id: "project-1",
      conversation_id: "conv-1",
      asset_kind: "file",
      asset_id: uploaded.id,
      display_name: uploaded.name,
      summary: "Uploaded chat attachment",
      metadata_json: {
        upload_status: "stored",
        mime_type: uploaded.content_type,
        size_bytes: uploaded.size_bytes,
      },
    };
    mocks.uploadProjectFile.mockResolvedValue(uploaded);
    mocks.promoteConversationAsset.mockResolvedValue(promoted);

    const harness = await mountController(startResearch);
    try {
      const file = new File(["zip"], uploaded.name, {
        type: "application/zip",
      });
      await act(async () => {
        harness.current.attachBuildContextFiles(fileListOf(file));
        harness.current.setInput("Build a Logistics Control workflow");
      });
      expect(harness.current.composerAttachments).toHaveLength(1);

      await act(async () => {
        await harness.current.handleSubmit(submitEvent());
      });

      expect(harness.current.composerAttachments).toEqual([]);
      expect(harness.current.input).toBe("");
      expect(startResearch).toHaveBeenCalledWith(
        "Build a Logistics Control workflow",
        "project-1",
        "conv-1",
        expect.objectContaining({
          attachmentAssetIds: ["server-asset-uuid-1"],
        }),
      );
    } finally {
      await harness.unmount();
    }
  });

  it("clears pending attachments when resetComposer is called", async () => {
    const harness = await mountController();
    try {
      const file = new File(["csv"], "shipments.csv", { type: "text/csv" });
      await act(async () => {
        harness.current.attachBuildContextFiles(fileListOf(file));
        harness.current.setInput("draft");
      });
      expect(harness.current.composerAttachments).toHaveLength(1);

      await act(async () => {
        harness.current.resetComposer();
      });

      expect(harness.current.composerAttachments).toEqual([]);
      expect(harness.current.input).toBe("");
    } finally {
      await harness.unmount();
    }
  });
});
