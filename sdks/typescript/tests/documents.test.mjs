import assert from "node:assert/strict";
import test from "node:test";

import {
  configureAppSdk,
  getDocumentPage,
  uploadDocument,
  verifyDocumentQuote,
} from "../dist/index.js";

const PROJECT = "00000000-0000-4000-8000-000000000100";
const DOCUMENT = "00000000-0000-4000-8000-000000000105";

function recordingFetch(requests, body) {
  return async (url, init) => {
    requests.push({ url, init });
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
}

test("a document is uploaded into the configured project", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(requests, { document_id: DOCUMENT, status: "indexed" }),
  });
  const pdf = new File([new Uint8Array([0x25, 0x50])], "report.pdf", {
    type: "application/pdf",
  });

  const result = await uploadDocument(pdf);

  assert.equal(result.document_id, DOCUMENT);
  assert.equal(requests[0].url, "https://lodge.example/api/documents/upload");
  assert.ok(requests[0].init.body instanceof FormData);
  assert.equal(requests[0].init.body.get("project_id"), PROJECT);
  assert.equal(requests[0].init.body.get("file").name, "report.pdf");
});

test("a page is read and a quote checked within the project", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: recordingFetch(requests, { status: "verified" }),
  });

  await getDocumentPage(DOCUMENT, 2);
  await verifyDocumentQuote(DOCUMENT, { quote: "exact words", chunkIndex: 0 });

  assert.equal(
    requests[0].url,
    `https://lodge.example/api/documents/${DOCUMENT}/pages/2?project_id=${PROJECT}`,
  );
  assert.equal(
    requests[1].url,
    `https://lodge.example/api/documents/${DOCUMENT}/verify-quote?project_id=${PROJECT}`,
  );
  assert.deepEqual(JSON.parse(requests[1].init.body), {
    quote: "exact words",
    chunk_index: 0,
  });
});

test("malformed page and quote requests are refused before any request", async () => {
  let called = false;
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    fetch: async () => {
      called = true;
      return new Response("{}");
    },
  });
  await assert.rejects(getDocumentPage(DOCUMENT, 0), /page must be a positive integer/);
  await assert.rejects(getDocumentPage("doc-1", 1), /documentId must be a UUID/);
  await assert.rejects(
    verifyDocumentQuote(DOCUMENT, { quote: "   ", pageNumber: 1 }),
    /quote must not be empty/,
  );
  await assert.rejects(
    verifyDocumentQuote(DOCUMENT, { quote: "x".repeat(4001), pageNumber: 1 }),
    /at most 4000 characters/,
  );
  assert.equal(called, false);
});
