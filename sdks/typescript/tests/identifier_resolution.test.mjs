import assert from "node:assert/strict";
import test from "node:test";

import {
  configureAppSdk,
  createClient,
  OntologyRequestError,
  resolveIdentifiers,
} from "../dist/index.js";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const SURVIVOR = "22222222-2222-4222-8222-222222222222";
const MEMBER = "33333333-3333-4333-8333-333333333333";

function serverResponse() {
  return {
    namespace: "court_metrics_team_id",
    entity_type: "team",
    items: [
      {
        value: "103361",
        normalized_value: "103361",
        status: "resolved",
        reason: null,
        matches: [
          {
            entity_id: SURVIVOR,
            entity_type: "team",
            canonical_name: "Bob Jones University men basketball",
            matched_via: "merged_member",
            merged_member_ids: [MEMBER],
          },
        ],
      },
      {
        value: "999",
        normalized_value: "999",
        status: "unresolved",
        reason: "no_live_match",
        matches: [],
      },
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

test("resolves a merged-away identifier through the project client", async () => {
  const requests = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  });

  const result = await client
    .ontology(PROJECT)
    .resolveIdentifiers("court_metrics_team_id", [103361, "999"], {
      entityType: "team",
    });

  assert.equal(
    requests[0].url,
    `https://lodge.example/api/ontology/identifiers/resolve?project_id=${PROJECT}`,
  );
  assert.equal(requests[0].init.method, "POST");
  assert.deepEqual(JSON.parse(requests[0].init.body), {
    namespace: "court_metrics_team_id",
    values: ["103361", "999"],
    entity_type: "team",
  });
  assert.deepEqual(result.items[0].matches, [
    {
      entityId: SURVIVOR,
      entityType: "team",
      canonicalName: "Bob Jones University men basketball",
      matchedVia: "merged_member",
      mergedMemberIds: [MEMBER],
    },
  ]);
  assert.equal(result.items[0].status, "resolved");
  assert.equal(result.items[1].status, "unresolved");
  assert.equal(result.items[1].reason, "no_live_match");
  assert.equal(result.entityType, "team");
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

  const result = await resolveIdentifiers("court_metrics_team_id", ["103361"]);

  assert.deepEqual(JSON.parse(requests[0].init.body), {
    namespace: "court_metrics_team_id",
    values: ["103361"],
    entity_type: null,
  });
  assert.equal(requests[0].init.headers["X-Lodge-Branch-Id"], "branch-1");
  assert.equal(result.items[0].matches[0].entityId, SURVIVOR);
});

test("rejects malformed arguments before any request", async () => {
  const requests = [];
  const ontology = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: recordingFetch(requests),
  }).ontology(PROJECT);

  await assert.rejects(
    ontology.resolveIdentifiers("", ["1"]),
    OntologyRequestError,
  );
  await assert.rejects(
    ontology.resolveIdentifiers("ns", []),
    OntologyRequestError,
  );
  await assert.rejects(
    ontology.resolveIdentifiers("ns", [""]),
    OntologyRequestError,
  );
  await assert.rejects(
    ontology.resolveIdentifiers("ns", [Number.NaN]),
    OntologyRequestError,
  );
  await assert.rejects(
    ontology.resolveIdentifiers("ns", ["1"], { entitytype: "team" }),
    OntologyRequestError,
  );
  assert.equal(requests.length, 0);
});
