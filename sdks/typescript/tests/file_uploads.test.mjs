import assert from "node:assert/strict";
import test from "node:test";
import { createHash } from "node:crypto";
import { createFileUploads } from "../dist/file_uploads.js";

const ID = "00000000-0000-4000-8000-000000000111";
const plan = {
  id: ID,
  status: "open",
  filename: "game.mov",
  size_bytes: 8,
  chunk_bytes: 4,
  received_bytes: 4,
  next_chunk_index: 1,
};
const file = (text) => new File([text], "game.mov");
const hash = (text) => createHash("sha256").update(text).digest("hex");

test("resume verifies the complete stored prefix before sending new bytes", async () => {
  const writes = [];
  const uploads = createFileUploads(
    {
      get: async (path) =>
        path.endsWith("/checksums") ? [hash("abcd")] : { ...plan },
      uploadPart: async (path, part, digest) => {
        writes.push(await part.text());
        assert.equal(digest, hash("efgh"));
        return { ...plan, received_bytes: 8, next_chunk_index: 2 };
      },
      post: async () => ({
        ...plan,
        status: "completed",
        completed_file: { id: "file" },
      }),
    },
    "project",
  );
  assert.deepEqual(
    await uploads.uploadFile(file("abcdefgh"), { resumeSessionId: ID }),
    { id: "file" },
  );
  assert.deepEqual(writes, ["efgh"]);
  writes.length = 0;
  await assert.rejects(
    uploads.uploadFile(file("xxxxefgh"), { resumeSessionId: ID }),
    /differs/,
  );
  assert.deepEqual(writes, []);
});

test("an aborted upload is cancelled on the server before rejecting", async () => {
  const abort = new AbortController();
  let cancelled = false;
  const uploads = createFileUploads(
    {
      post: async () => ({ ...plan }),
      delete: async () => {
        cancelled = true;
      },
    },
    "project",
  );
  await assert.rejects(
    uploads.uploadFile(file("abcdefgh"), {
      signal: abort.signal,
      onSession: () => abort.abort(),
    }),
    { name: "AbortError" },
  );
  assert.equal(cancelled, true);
});

test("retrying failed finalization still verifies the selected file", async () => {
  let finalized = false;
  const uploads = createFileUploads(
    {
      get: async (path) =>
        path.endsWith("/checksums")
          ? [hash("abcd"), hash("efgh")]
          : {
              ...plan,
              status: "failed",
              received_bytes: 8,
              next_chunk_index: 2,
            },
      post: async () => {
        finalized = true;
        throw new Error("Should not finalize different bytes");
      },
    },
    "project",
  );
  await assert.rejects(
    uploads.uploadFile(file("xxxxefgh"), { resumeSessionId: ID }),
    /differs/,
  );
  assert.equal(finalized, false);
});

test("an excessive server chunk cannot make the client buffer a whole broadcast", async () => {
  const uploads = createFileUploads(
    {
      post: async () => ({ ...plan, chunk_bytes: 50_000_000_000 }),
    },
    "project",
  );
  await assert.rejects(
    uploads.uploadFile(file("abcdefgh")),
    /invalid upload plan/,
  );
});

test("cancellation that loses to a completed commit returns its actual receipt", async () => {
  const abort = new AbortController();
  const uploads = createFileUploads(
    {
      post: async () => ({ ...plan }),
      delete: async () => {
        throw new Error("already completed");
      },
      get: async () => ({
        ...plan,
        status: "completed",
        completed_file: { id: "committed" },
      }),
    },
    "project",
  );
  assert.deepEqual(
    await uploads.uploadFile(file("abcdefgh"), {
      signal: abort.signal,
      onSession: () => abort.abort(),
    }),
    { id: "committed" },
  );
});
