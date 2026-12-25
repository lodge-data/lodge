import assert from "node:assert/strict";
import test from "node:test";

import {
  configureAppSdk,
  createClient,
  OntologyRequestError,
  traverseRelationships,
} from "../dist/index.js";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const START = "22222222-2222-4222-8222-222222222222";
const OTHER = "33333333-3333-4333-8333-333333333333";

function serverResponse() {
  return {
    start_entity_ids: [START],
    edges: [
      {
        id: "44444444-4444-4444-8444-444444444444",
        relationship_type: "mentored",
        from_entity_id: START,
        to_entity_id: OTHER,
        depth: 1,
      },
    ],
    entities: [
      { id: START, entity_type: "coach", canonical_name: "Ada", depth: 0 },
      { id: OTHER, entity_type: "coach", canonical_name: "Bo", depth: 1 },
    ],
    depth_reached: 1,
    truncated: true,
    truncated_reason: "max_depth",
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

test("walks relationships in one request through the project client", async () => {
  const requests = [];
  const ontology = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  }).ontology(PROJECT);

  const walk = await ontology.traverseRelationships([START], {
    relationshipTypes: ["mentored"],
    direction: "both",
    maxDepth: 4,
    maxEdges: 200,
    entityTypes: ["coach"],
    view: "summary",
    validAt: "2024-01-01T00:00:00Z",
  });

  assert.equal(requests.length, 1);
  assert.equal(
    requests[0].url,
    `https://lodge.example/api/ontology/relationships/traverse?project_id=${PROJECT}`,
  );
  assert.equal(requests[0].init.method, "POST");
  assert.deepEqual(JSON.parse(requests[0].init.body), {
    start_entity_ids: [START],
    relationship_types: ["mentored"],
    direction: "both",
    max_depth: 4,
    max_edges: 200,
    entity_types: ["coach"],
    view: "summary",
    valid_at: "2024-01-01T00:00:00Z",
  });
  assert.deepEqual(walk.startEntityIds, [START]);
  assert.equal(walk.edges[0].depth, 1);
  assert.deepEqual(walk.entities[1], {
    id: OTHER,
    entityType: "coach",
    canonicalName: "Bo",
    depth: 1,
  });
  assert.equal(walk.depthReached, 1);
  assert.equal(walk.truncated, true);
  assert.equal(walk.truncatedReason, "max_depth");
});

test("leaves the server defaults alone when no bound is given", async () => {
  const requests = [];
  const ontology = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  }).ontology(PROJECT);

  await ontology.traverseRelationships([START], {
    relationshipTypes: ["mentored", "coached_under"],
  });

  assert.deepEqual(JSON.parse(requests[0].init.body), {
    start_entity_ids: [START],
    relationship_types: ["mentored", "coached_under"],
  });
});

test("the workspace named import sends the same request", async () => {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: PROJECT,
    apiKey: "exk_test",
    projectBranchId: "branch-1",
    fetch: recordingFetch(requests),
  });

  const walk = await traverseRelationships([START], {
    relationshipTypes: ["mentored"],
    includeEntities: false,
  });

  assert.deepEqual(JSON.parse(requests[0].init.body), {
    start_entity_ids: [START],
    relationship_types: ["mentored"],
    include_entities: false,
  });
  assert.equal(requests[0].init.headers["X-Lodge-Branch-Id"], "branch-1");
  assert.equal(walk.edges.length, 1);
});

test("rejects malformed arguments before any request", async () => {
  const requests = [];
  const ontology = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  }).ontology(PROJECT);

  for (const call of [
    () => ontology.traverseRelationships([], { relationshipTypes: ["a"] }),
    () => ontology.traverseRelationships(["nope"], { relationshipTypes: ["a"] }),
    () => ontology.traverseRelationships([START], { relationshipTypes: [] }),
    () => ontology.traverseRelationships([START], {}),
    () =>
      ontology.traverseRelationships([START], {
        relationshipTypes: ["a"],
        direction: "sideways",
      }),
    () =>
      ontology.traverseRelationships([START], {
        relationshipTypes: ["a"],
        maxDepth: 0,
      }),
    () =>
      ontology.traverseRelationships([START], {
        relationshipTypes: ["a"],
        unknown: true,
      }),
  ]) {
    await assert.rejects(call(), OntologyRequestError);
  }
  assert.equal(requests.length, 0);
});
