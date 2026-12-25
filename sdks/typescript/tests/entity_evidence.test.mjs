import assert from "node:assert/strict";
import test from "node:test";

import {
  assertPropertyFromDocument,
  configureAppSdk,
  createClient,
  EntityEvidenceRequestError,
} from "../dist/index.js";

const PROJECT = "00000000-0000-4000-8000-000000000100";
const ENTITY = "00000000-0000-4000-8000-000000000101";
const DOCUMENT = "00000000-0000-4000-8000-000000000105";
const CHUNK = "00000000-0000-4000-8000-000000000106";

function recordingFetch(requests, body, status = 201) {
  return async (url, init) => {
    requests.push({ url, init });
    return new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  };
}

test("a property is asserted from a document quote in the project", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(requests, { entity_id: ENTITY }),
  });

  const result = await assertPropertyFromDocument(ENTITY, "max flow rate", {
    value: 120,
    documentId: DOCUMENT,
    pageNumber: 14,
    quote: "shall not exceed 120 gallons per minute",
    chunkId: CHUNK,
  });

  assert.equal(result.entity_id, ENTITY);
  assert.equal(
    requests[0].url,
    `https://lodge.example/api/ontology/entities/${ENTITY}/properties/max%20flow%20rate/document-evidence`,
  );
  assert.equal(requests[0].init.method, "POST");
  assert.deepEqual(JSON.parse(requests[0].init.body), {
    value: 120,
    document_id: DOCUMENT,
    page_number: 14,
    quote: "shall not exceed 120 gallons per minute",
    corrects: false,
    chunk_id: CHUNK,
  });
});

test("the external client exposes the same write on operations", async () => {
  const requests = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    fetch: recordingFetch(requests, { entity_id: ENTITY }),
  });

  await client.operations(PROJECT).assertPropertyFromDocument(ENTITY, "limit", {
    value: { value: 5, valid_from: "2026-01-01" },
    documentId: DOCUMENT,
    pageNumber: 1,
    quote: "five",
    corrects: true,
  });

  const body = JSON.parse(requests[0].init.body);
  assert.equal("project_id" in body, false);
  assert.equal(body.corrects, true);
  assert.equal("chunk_id" in body, false);
});

test("bad input is refused before a request is sent", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(requests, {}),
  });
  const valid = { value: 1, documentId: DOCUMENT, pageNumber: 1, quote: "one" };
  const cases = [
    ["not-a-uuid", "limit", valid],
    [ENTITY, "", valid],
    [ENTITY, "_internal", valid],
    [ENTITY, "a/b", valid],
    [ENTITY, "limit", { ...valid, pageNumber: 0 }],
    [ENTITY, "limit", { ...valid, pageNumber: 1.5 }],
    [ENTITY, "limit", { ...valid, quote: "   " }],
    [ENTITY, "limit", { ...valid, quote: "x".repeat(4001) }],
    [ENTITY, "limit", { ...valid, documentId: "doc" }],
    [ENTITY, "limit", { ...valid, chunkId: "chunk" }],
    [ENTITY, "limit", { ...valid, corrects: "yes" }],
    [ENTITY, "limit", { ...valid, value: undefined }],
    [ENTITY, "limit", { ...valid, extra: true }],
  ];
  for (const [entityId, property, input] of cases) {
    await assert.rejects(
      assertPropertyFromDocument(entityId, property, input),
      EntityEvidenceRequestError,
    );
  }
  assert.equal(requests.length, 0);
});

test("a quote the server cannot verify rejects with its detail", async () => {
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(
      [],
      {
        detail: {
          message: "The quote does not back this value: not on page 2.",
          verification: { status: "mismatch", found_on_pages: [1] },
        },
      },
      422,
    ),
  });

  await assert.rejects(
    assertPropertyFromDocument(ENTITY, "limit", {
      value: 1,
      documentId: DOCUMENT,
      pageNumber: 2,
      quote: "one",
    }),
    (error) => error.status === 422,
  );
});
