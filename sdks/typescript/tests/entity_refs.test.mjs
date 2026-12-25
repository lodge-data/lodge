import assert from "node:assert/strict";
import test from "node:test";

import { configureAppSdk, createClient, resolveEntities } from "../dist/index.js";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const SURVIVOR = "22222222-2222-4222-8222-222222222222";
const MERGED = "33333333-3333-4333-8333-333333333333";
const DELETED = "44444444-4444-4444-8444-444444444444";
const SUCCESSOR = "55555555-5555-4555-8555-555555555555";
const UNKNOWN = "66666666-6666-4666-8666-666666666666";

function serverResponse() {
  return {
    items: [{ id: SURVIVOR, canonical_name: "Survivor" }],
    refs: [
      { requested_id: MERGED, status: "redirect", entity_id: SURVIVOR },
      {
        requested_id: DELETED,
        status: "tombstone",
        reason: "deleted_by_branch_merge",
        successor_id: SUCCESSOR,
        deleted_at: "2026-11-02T00:00:00Z",
      },
      { requested_id: UNKNOWN, status: "not_found" },
    ],
  };
}

function recordingFetch(requests) {
  return async (url, init) => {
    requests.push({ url, init });
    return new Response(JSON.stringify(serverResponse()), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
}

test("resolveEntities returns the rows and one ref per requested id", async () => {
  const requests = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  });

  const result = await client
    .ontology(PROJECT)
    .resolveEntities([MERGED, DELETED, UNKNOWN], { includeAll: true });

  assert.equal(
    requests[0].url,
    `https://lodge.example/api/ontology/entities/batch?project_id=${PROJECT}`,
  );
  assert.deepEqual(JSON.parse(requests[0].init.body), {
    entity_ids: [MERGED, DELETED, UNKNOWN],
    fields: [],
    view: "full",
    include_all: true,
  });
  assert.deepEqual(
    result.items.map((item) => item.id),
    [SURVIVOR],
  );
  assert.deepEqual(result.refs, [
    {
      requestedId: MERGED,
      status: "redirect",
      entityId: SURVIVOR,
      reason: null,
      successorId: null,
      deletedAt: null,
    },
    {
      requestedId: DELETED,
      status: "tombstone",
      entityId: null,
      reason: "deleted_by_branch_merge",
      successorId: SUCCESSOR,
      deletedAt: "2026-11-02T00:00:00Z",
    },
    {
      requestedId: UNKNOWN,
      status: "not_found",
      entityId: null,
      reason: null,
      successorId: null,
      deletedAt: null,
    },
  ]);
});

test("getEntities keeps returning the rows only", async () => {
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch([]),
  });

  const rows = await client.ontology(PROJECT).getEntities([MERGED]);

  assert.deepEqual(
    rows.map((row) => row.id),
    [SURVIVOR],
  );
});

test("the workspace named import resolves the same way", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  });

  const result = await resolveEntities([MERGED]);

  assert.equal(result.refs[0].status, "redirect");
  assert.equal(requests[0].init.method, "POST");
});
