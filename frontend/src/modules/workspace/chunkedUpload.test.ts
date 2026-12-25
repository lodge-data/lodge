import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { uploadFileInChunks } from "./chunkedUpload";

const apiFetch = vi.hoisted(() => vi.fn());

vi.mock("@/api/client", () => ({ apiFetch }));

interface FakeSession {
  id: string;
  chunk_bytes: number;
  received_bytes: number;
  next_chunk_index: number;
  status: string;
  filename: string;
  size_bytes: number;
}

/**
 * A server that behaves like the real one: it owns the chunk size, it
 * owns the cursor, and the client is expected to follow whatever cursor
 * comes back rather than counting chunks itself.
 */
function fakeServer(options: { chunkBytes: number; totalBytes: number }) {
  const received: string[] = [];
  const session: FakeSession = {
    id: "00000000-0000-4000-8000-000000000111",
    status: "open",
    filename: "bios.mov",
    size_bytes: options.totalBytes,
    chunk_bytes: options.chunkBytes,
    received_bytes: 0,
    next_chunk_index: 0,
  };
  const digests: string[] = [];

  apiFetch.mockImplementation(async (path: string, init: RequestInit = {}) => {
    if (path.endsWith("/upload/sessions")) return { ...session };
    if (path.includes("/chunks/")) {
      const index = Number(path.split("/chunks/")[1]);
      const blob = init.body as Blob;
      digests.push(
        String((init.headers as Record<string, string>)["X-Lodge-SHA256"]),
      );
      received.push(await blob.text());
      session.next_chunk_index = index + 1;
      session.received_bytes = Math.min(
        session.received_bytes + blob.size,
        options.totalBytes,
      );
      return { ...session };
    }
    if (path.endsWith("/finalize")) {
      return {
        ...session,
        status: "completed",
        completed_file: {
          id: "file-1",
          name: "bios",
          filename: "bios.mov",
          content_type: "video/quicktime",
          size_bytes: options.totalBytes,
          project_id: "project-1",
          extra_metadata: null,
          has_blob: true,
        },
      };
    }
    return undefined;
  });

  return { received, digests };
}

function movFile(contents: string): File {
  return new File([contents], "bios.mov", { type: "video/quicktime" });
}

describe("uploadFileInChunks", () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("sends the whole file in ordered slices and completes", async () => {
    const server = fakeServer({ chunkBytes: 4, totalBytes: 10 });

    const file = await uploadFileInChunks("project-1", movFile("abcdefghij"));

    expect(server.received).toEqual(["abcd", "efgh", "ij"]);
    expect(file.id).toBe("file-1");
  });

  it("reports progress from the server's cursor, not its own count", async () => {
    fakeServer({ chunkBytes: 4, totalBytes: 10 });
    const seen: number[] = [];

    await uploadFileInChunks("project-1", movFile("abcdefghij"), (sentBytes) =>
      seen.push(sentBytes),
    );

    expect(seen).toEqual([0, 4, 8, 10, 10]);
  });

  it("sends a digest with every chunk", async () => {
    const server = fakeServer({ chunkBytes: 4, totalBytes: 8 });

    await uploadFileInChunks("project-1", movFile("abcdefgh"));

    expect(server.digests).toHaveLength(2);
    for (const digest of server.digests) {
      expect(digest).toMatch(/^[0-9a-f]{64}$/);
    }
  });

  it("keeps the upload available after a connection failure", async () => {
    const sessionId = "00000000-0000-4000-8000-000000000111";
    apiFetch.mockImplementation(async (path: string) => {
      if (path.endsWith("/upload/sessions"))
        return {
          id: sessionId,
          status: "open",
          filename: "bios.mov",
          size_bytes: 8,
          chunk_bytes: 4,
          received_bytes: 0,
          next_chunk_index: 0,
        };
      throw new Error("connection lost");
    });
    await expect(
      uploadFileInChunks("project-1", movFile("abcdefgh")),
    ).rejects.toMatchObject({ sessionId });
    expect(
      apiFetch.mock.calls.some(([, init]) => init?.method === "DELETE"),
    ).toBe(false);
  });
});
