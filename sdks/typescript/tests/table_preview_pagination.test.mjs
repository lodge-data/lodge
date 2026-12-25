import assert from "node:assert/strict";
import test from "node:test";

import { configureAppSdk, previewTable } from "../dist/index.js";

test("table previews can continue within a pinned transaction", async () => {
  const project = "00000000-0000-4000-8000-000000000100";
  const table = "00000000-0000-4000-8000-000000000101";
  const transaction = "00000000-0000-4000-8000-000000000102";
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: project,
    fetch: async (url) => {
      requests.push(new URL(url));
      return new Response(JSON.stringify({ rows: [], has_more: false }), {
        headers: { "content-type": "application/json" },
      });
    },
  });
  await previewTable(table);
  assert.equal(requests[0].searchParams.get("offset"), null);
  await previewTable(table, { limit: 100, offset: 100, asOfTransaction: transaction });
  assert.equal(requests[1].searchParams.get("limit"), "100");
  assert.equal(requests[1].searchParams.get("offset"), "100");
  assert.equal(requests[1].searchParams.get("as_of_transaction"), transaction);
  for (const offset of [-1, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
    await assert.rejects(previewTable(table, { offset }), /offset must be/);
  }
  assert.equal(requests.length, 2);
});
