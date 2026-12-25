import assert from "node:assert/strict";
import test from "node:test";

import { configureAppSdk, createClient, getEntityDocumentCitations } from "../dist/index.js";

const PROJECT = "00000000-0000-4000-8000-000000000100";
const ENTITY = "00000000-0000-4000-8000-000000000101";
const DOCUMENT = "00000000-0000-4000-8000-000000000105";
const CHUNK = "00000000-0000-4000-8000-000000000106";

function recordingFetch(requests, body) {
  return async (url, init) => {
    requests.push({ url, init });
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
}

const ANSWER = {
  properties: {
    "height limit": [
      {
        document_id: DOCUMENT,
        document_title: "Conditions of approval",
        page_number: 3,
        chunk_id: CHUNK,
        quote: "shall not exceed 75 feet",
        verification: { status: "verified" },
        recorded_at: "2026-11-08T12:00:00Z",
        value_fingerprint: "abc",
      },
    ],
  },
  withheld_count: 2,
  complete: true,
};

test("an app reads the cited quotes behind an entity's values", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(requests, ANSWER),
  });

  const result = await getEntityDocumentCitations(ENTITY);

  const url = new URL(requests[0].url);
  assert.equal(url.pathname, `/api/ontology/entities/${ENTITY}/document-citations`);
  assert.equal(url.searchParams.get("project_id"), PROJECT);
  assert.equal(requests[0].init.method ?? "GET", "GET");
  assert.deepEqual(result, {
    properties: {
      "height limit": [
        {
          documentId: DOCUMENT,
          documentTitle: "Conditions of approval",
          pageNumber: 3,
          chunkId: CHUNK,
          quote: "shall not exceed 75 feet",
          verification: { status: "verified" },
            recordedAt: "2026-11-08T12:00:00Z",
          valueFingerprint: "abc",
        },
      ],
    },
    withheldCount: 2,
    complete: true,
  });
});

test("a citation missing optional fields reads as null, and an incomplete read says so", async () => {
  const requests = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    fetch: recordingFetch(requests, {
      properties: { capacity: [{ document_id: DOCUMENT, quote: "900 MW" }] },
      withheld_count: 0,
      complete: false,
    }),
  });

  const result = await client.ontology(PROJECT).getEntityDocumentCitations(ENTITY);

  assert.deepEqual(result.properties.capacity[0], {
    documentId: DOCUMENT,
    documentTitle: null,
    pageNumber: null,
    chunkId: null,
    quote: "900 MW",
    verification: null,
    recordedAt: "",
    valueFingerprint: null,
  });
  assert.equal(result.complete, false);
});

test("an entity id that is not a UUID is refused before any request", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(requests, ANSWER),
  });
  await assert.rejects(() => getEntityDocumentCitations("not-an-id"));
  assert.equal(requests.length, 0);
});
