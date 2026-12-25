import assert from "node:assert/strict";
import test from "node:test";

import { configureAppSdk, createEntity, getFileContent, uploadFile } from "../dist/index.js";

const PROJECT = "00000000-0000-4000-8000-000000000100";
const FILE_ID = "00000000-0000-4000-8000-000000000104";

test("a photo is uploaded, then named as the new object's evidence", async () => {
  const requests = [];
  const fetch = async (url, init) => {
    requests.push({ url, init });
    const path = new URL(url).pathname;
    const plan = {
      id: "00000000-0000-4000-8000-000000000111",
      status: "open",
      filename: "receipt.jpg",
      size_bytes: 3,
      chunk_bytes: 8,
      received_bytes: 0,
      next_chunk_index: 0,
    };
    const body = path.endsWith("/sessions")
      ? plan
      : path.includes("/chunks/")
        ? { ...plan, received_bytes: 3, next_chunk_index: 1 }
        : path.endsWith("/finalize")
          ? {
              ...plan,
              status: "completed",
              completed_file: { id: FILE_ID, filename: "receipt.jpg" },
            }
          : { id: "entity-1", entity_type: "receipt" };
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    apiKey: "exk_test",
    fetch,
  });

  const photo = new File([new Uint8Array([0xff, 0xd8, 0xff])], "receipt.jpg", {
    type: "image/jpeg",
  });
  const file = await uploadFile(photo);
  await createEntity({
    entityType: "receipt",
    name: "Receipt",
    evidenceFileIds: [file.id],
  });

  assert.equal(
    requests[0].url,
    `https://lodge.example/api/projects/${PROJECT}/files/upload/sessions`,
  );
  assert.ok(requests[1].init.body instanceof Blob);
  assert.equal(
    requests[1].init.headers["Content-Type"],
    "application/octet-stream",
  );
  assert.match(requests[1].init.headers["X-Lodge-SHA256"], /^[0-9a-f]{64}$/);
  assert.equal(requests[3].url, "https://lodge.example/api/ontology/entities");
  assert.deepEqual(JSON.parse(requests[3].init.body), {
    project_id: PROJECT,
    entity_type: "receipt",
    canonical_name: "Receipt",
    properties: {},
    evidence_file_ids: [FILE_ID],
  });
});

test("an evidence id that is not a file id is refused before any request", async () => {
  let called = false;
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: async () => {
      called = true;
      return new Response("{}");
    },
  });
  await assert.rejects(
    createEntity({
      entityType: "receipt",
      name: "R",
      evidenceFileIds: ["receipt.jpg"],
    }),
    /evidenceFileIds\[0\] must be a UUID/,
  );
  assert.equal(called, false);
});

test("getFileContent rejects when a project file is missing or unavailable", async () => {
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    apiKey: "exk_test",
    fetch: async () => new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }),
  });
  await assert.rejects(getFileContent(FILE_ID), /File not found/);
});
