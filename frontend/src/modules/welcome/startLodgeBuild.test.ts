import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ request: vi.fn(), upload: vi.fn() }));
vi.mock("@/hooks/researchStreamRequest", () => ({ requestResearchStream: mocks.request }));
vi.mock("@/modules/research-agent/workspaceTabRequests", () => ({
  createWorkspaceConversationOnce: () => Promise.resolve({ id: "chat-1" }),
}));
vi.mock("@/modules/research-agent/composerAttachmentUpload", () => ({
  materializeComposerAttachmentBatch: mocks.upload,
}));
vi.mock("@/modules/research-agent/ResearchViewModel", () => ({ fileToAttachment: (f: File) => f }));

const { startLodgeBuild } = await import("./startLodgeBuild");

beforeEach(() => {
  mocks.request.mockReset();
  mocks.upload.mockReset().mockResolvedValue({ attachments: [{ asset: { id: "f1" } }], failed: false });
});

it("returns the chat once Lodge has the message and its files", async () => {
  mocks.request.mockResolvedValue(new Response("data: {}\n\n"));
  await expect(startLodgeBuild("p1", "Build it", [])).resolves.toBe("chat-1");
  expect(mocks.request.mock.calls[0].slice(0, 4)).toEqual([
    "Build it", "p1", "chat-1", { attachmentAssetIds: ["f1"] },
  ]);
});

it("stays on the page when Lodge refuses the message", async () => {
  mocks.request.mockResolvedValue(
    new Response(JSON.stringify({ detail: "No model is connected" }), { status: 503 }),
  );
  await expect(startLodgeBuild("p1", "Build it", [])).rejects.toThrow();
});

it("sends nothing when a file could not be added", async () => {
  mocks.upload.mockResolvedValue({ attachments: [], failed: true });
  await expect(startLodgeBuild("p1", "Build it", [])).rejects.toThrow("could not be added");
  expect(mocks.request).not.toHaveBeenCalled();
});
